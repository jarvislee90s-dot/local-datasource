"""Baostock 子进程硬超时隔离 worker 与调用封装。

Baostock 底层为无超时阻塞 TCP socket，连续批量请求时极易挂起且污染
模块级全局状态。真实 baostock 调用一律在独立子进程执行，超时直接强杀
并按需重启重试；若单测通过 ``sys.modules["baostock"]`` 注入了无 ``__file__``
的假模块，则在进程内直接调用以保持单测兼容性。
"""
from __future__ import annotations

import contextlib
import importlib.util
import io
import json
import subprocess
import sys
from typing import Any

from local_datasource.config import load_config


def _baostock_adjust_flag(adjust: str | None) -> str:
    adj = (adjust or "none").lower()
    if adj == "hfq":
        return "1"
    if adj == "qfq":
        return "2"
    return "3"


def _collect_resultset(rs: Any, op: str) -> tuple[list[str], list[list[str]]]:
    err_code = getattr(rs, "error_code", "0")
    if err_code != "0":
        raise ConnectionError(
            f"Baostock {op} failed ({err_code}): {getattr(rs, 'error_msg', '')}"
        )
    rows: list[list[str]] = []
    while rs.next():
        rows.append(rs.get_row_data())
    fields = list(getattr(rs, "fields", None) or [])
    return fields, rows


def _exec_baostock_in_process(op: str, params: dict[str, Any]) -> tuple[list[str], list[list[str]]]:
    """在当前进程执行单次 Baostock 请求（供 worker 子进程及单测 mock 模块使用）。"""
    import baostock as bs

    # Baostock login/logout 会向 stdout 打印噪声，必须重定向以免污染子进程 JSON 输出
    sink = io.StringIO()
    with contextlib.redirect_stdout(sink):
        login_res = bs.login()
    if getattr(login_res, "error_code", "0") != "0":
        raise ConnectionError(
            f"Baostock login failed: {getattr(login_res, 'error_msg', '')}"
        )
    try:
        with contextlib.redirect_stdout(sink):
            if op == "daily":
                rs = bs.query_history_k_data_plus(
                    params["bs_code"],
                    "date,open,high,low,close,volume,amount,turn,pctChg",
                    start_date=params.get("start_date") or "",
                    end_date=params.get("end_date") or "",
                    frequency="d",
                    adjustflag=_baostock_adjust_flag(params.get("adjust")),
                )
            elif op == "min":
                freq_str = str(params.get("freq") or "5").strip().lower().strip("m")
                rs = bs.query_history_k_data_plus(
                    params["bs_code"],
                    "time,open,high,low,close,volume,amount",
                    start_date=params.get("start_date") or "",
                    end_date=params.get("end_date") or "",
                    frequency=freq_str,
                    adjustflag=_baostock_adjust_flag(params.get("adjust")),
                )
            elif op == "adjust_factor":
                rs = bs.query_adjust_factor(
                    code=params["bs_code"],
                    start_date=params.get("start_date") or "",
                    end_date=params.get("end_date") or "",
                )
            elif op == "hs300_cons":
                rs = bs.query_hs300_stocks(date=params.get("date") or "")
            elif op == "zz500_cons":
                rs = bs.query_zz500_stocks(date=params.get("date") or "")
            elif op == "sz50_cons":
                rs = bs.query_sz50_stocks(date=params.get("date") or "")
            elif op == "industry":
                rs = bs.query_stock_industry(
                    code=params.get("bs_code") or "",
                    date=params.get("date") or "",
                )
            else:
                raise ValueError(f"Unsupported baostock op: {op}")
            return _collect_resultset(rs, op)
    finally:
        with contextlib.redirect_stdout(sink):
            bs.logout()


def _is_mocked_baostock_loaded() -> bool:
    mod = sys.modules.get("baostock")
    if mod is None:
        return False
    return getattr(mod, "__file__", None) is None


def run_baostock_isolated(
    op: str,
    params: dict[str, Any],
    *,
    timeout: float | None = None,
    retries: int = 1,
) -> tuple[list[str], list[list[str]]]:
    """在可强杀的独立子进程中执行 Baostock 查询（测试 mock 模块自动走进程内）。"""
    if _is_mocked_baostock_loaded():
        return _exec_baostock_in_process(op, params)

    if importlib.util.find_spec("baostock") is None:
        raise ImportError("baostock 未安装，请运行 uv sync 或 pip install baostock")

    if timeout is None:
        cfg_timeout = float(load_config().routing.timeout_seconds)
        eff_timeout = cfg_timeout if cfg_timeout > 0 else 15.0
    else:
        eff_timeout = float(timeout)

    payload = json.dumps({"op": op, "params": params}, ensure_ascii=False)
    attempts = max(1, int(retries) + 1)
    last_exc: Exception | None = None

    for _ in range(attempts):
        try:
            proc = subprocess.run(
                [sys.executable, "-m", "local_datasource.providers.baostock_worker"],
                input=payload,
                text=True,
                capture_output=True,
                timeout=eff_timeout,
                check=False,
            )
        except subprocess.TimeoutExpired as exc:
            last_exc = TimeoutError(
                f"Baostock {op} timed out after {eff_timeout}s (retried {retries}x)"
            )
            last_exc.__cause__ = exc
            continue

        stdout = (proc.stdout or "").strip()
        if not stdout:
            stderr = (proc.stderr or "").strip()
            last_exc = ConnectionError(
                f"Baostock worker {op} exited {proc.returncode} with empty output: {stderr[:300]}"
            )
            continue

        try:
            resp = json.loads(stdout.splitlines()[-1])
        except json.JSONDecodeError as exc:
            last_exc = ConnectionError(
                f"Baostock worker {op} returned invalid JSON: {stdout[:200]}"
            )
            last_exc.__cause__ = exc
            continue

        if not resp.get("ok"):
            raise ConnectionError(resp.get("error") or f"Baostock {op} failed")

        return list(resp.get("fields") or []), list(resp.get("rows") or [])

    assert last_exc is not None
    raise last_exc


def _main() -> int:
    real_stdout = sys.stdout
    try:
        raw = sys.stdin.read()
        req = json.loads(raw or "{}")
        op = str(req["op"])
        params = dict(req.get("params") or {})
        fields, rows = _exec_baostock_in_process(op, params)
        real_stdout.write(json.dumps({"ok": True, "fields": fields, "rows": rows}, ensure_ascii=False))
        real_stdout.flush()
        return 0
    except Exception as exc:  # noqa: BLE001 - worker 统一序列化异常回父进程
        real_stdout.write(
            json.dumps({"ok": False, "error": f"{type(exc).__name__}: {exc}"}, ensure_ascii=False)
        )
        real_stdout.flush()
        return 1


if __name__ == "__main__":
    raise SystemExit(_main())
