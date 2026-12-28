"""akshare 1.20.x / 1.18.x 双版本轻量兼容层与 V8/Sina 串行锁。

所有调用均在调用方传入的 ``ak_mod`` 上解析属性，确保单测
``monkeypatch.setattr(provider.ak, ...)`` 继续 100% 生效。
"""
from __future__ import annotations

import inspect
import threading
from collections.abc import Callable
from typing import Any


_SINA_V8_LOCK = threading.RLock()


class AkshareCompatError(AttributeError):
    """akshare 当前版本缺少目标接口（主名与兼容旧名均不存在）。"""


def _accepts_kwargs_like(fn: Any, expected_keys: set[str]) -> bool | None:
    """判断函数签名是否接受目标关键字参数；无法判定或存在 **kwargs 时返回 None。"""
    try:
        sig = inspect.signature(fn)
    except (TypeError, ValueError):
        return None
    params = sig.parameters
    if any(p.kind is inspect.Parameter.VAR_KEYWORD for p in params.values()):
        return None
    return expected_keys.issubset(params.keys())


def call_ak(
    ak_mod: Any,
    primary: str,
    legacy: str | None = None,
    *,
    legacy_kwargs_fn: Callable[[dict[str, Any]], dict[str, Any]] | None = None,
    adapt_signature: bool = False,
    serialize: bool = False,
    **kwargs: Any,
) -> Any:
    """调用 akshare 接口，自动兼容 1.20 新名/新参 与 1.18 旧名/旧参。

    解析顺序：
    1. 优先取 ``ak_mod.<primary>``；
    2. 缺失且提供 ``legacy`` 时回退 ``ak_mod.<legacy>`` 并应用 ``legacy_kwargs_fn``；
    3. ``adapt_signature=True`` 且提供 ``legacy_kwargs_fn`` 时，按签名决定是否把
       1.20 关键字参数转换回 1.18 形式（用于同名改参接口）；
    4. 均不存在时抛 ``AkshareCompatError``（继承 ``AttributeError``，路由器不冷却厂商）。
    """
    fn = getattr(ak_mod, primary, None)
    used_legacy = False
    if fn is None and legacy:
        fn = getattr(ak_mod, legacy, None)
        used_legacy = fn is not None
    if fn is None:
        hint = f"{primary} / {legacy}" if legacy else primary
        raise AkshareCompatError(
            f"akshare 缺少接口 {hint}，请检查或升级 akshare>=1.20.74"
        )

    call_kwargs = dict(kwargs)
    if used_legacy and legacy_kwargs_fn is not None:
        call_kwargs = legacy_kwargs_fn(call_kwargs)
    elif adapt_signature and legacy_kwargs_fn is not None and call_kwargs:
        accepts_primary = _accepts_kwargs_like(fn, set(call_kwargs.keys()))
        if accepts_primary is False:
            adapted = legacy_kwargs_fn(call_kwargs)
            accepts_legacy = _accepts_kwargs_like(fn, set(adapted.keys()))
            if accepts_legacy is not False:
                call_kwargs = adapted

    if serialize:
        with _SINA_V8_LOCK:
            return fn(**call_kwargs)
    return fn(**call_kwargs)
