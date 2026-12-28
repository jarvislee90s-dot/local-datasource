"""统一输出格式化模块。

将各个 provider 返回的 DataFrame 写入 CSV 文件，并生成可读的前 N 行预览摘要。
"""
from pathlib import Path

import pandas as pd


_DATE_COLUMNS = ("date", "datetime", "日期", "报告日", "交易日期")


def _extract_date_range(df: pd.DataFrame) -> str | None:
    """若 DataFrame 含常见日期列且非空，返回 ``min ~ max`` 字符串。"""
    if df.empty:
        return None
    for col in _DATE_COLUMNS:
        if col in df.columns:
            series = df[col].dropna().astype(str).str.strip()
            series = series[series != ""]
            if not series.empty:
                return f"{series.min()} ~ {series.max()}"
    return None


def format_csv_output(
    df: pd.DataFrame,
    file_path: str,
    preview_rows: int = 5,
    source_label: str | None = None,
    warning: str | None = None,
) -> tuple[str, str]:
    """把 DataFrame 输出为 CSV，并返回文件路径与预览文本。

    参数:
        df: 待写入的数据
        file_path: 目标 CSV 路径
        preview_rows: 预览行数，默认 5 行（轻量结果 <=20 行且 <=12 列时自动展示全表）
        source_label: 可选的数据源标注，非空时在摘要中追加 Source 信息
        warning: 可选的告警文本，非空时在摘要顶部输出 Warning 行

    返回:
        (file_path, 包含行数、列数、日期范围和预览的文本摘要)
    """
    path = Path(file_path)
    # 自动创建目标目录，避免目录不存在导致写入失败
    path.parent.mkdir(parents=True, exist_ok=True)
    # 使用 utf-8-sig 以兼容 Excel 打开中文
    df.to_csv(path, index=False, encoding="utf-8-sig")

    effective_preview = len(df) if (preview_rows == 5 and len(df) <= 20 and len(df.columns) <= 12) else preview_rows
    preview_df = df.head(effective_preview)
    preview = preview_df.to_csv(index=False, encoding="utf-8-sig").strip()

    date_range = _extract_date_range(df)
    range_line = f"\nDate range: {date_range}" if date_range else ""
    source_part = f", Source: {source_label}" if source_label else ""
    warn_prefix = ""
    if warning and str(warning).strip():
        w = str(warning).strip()
        warn_prefix = f"{w}\n" if w.startswith("Warning:") else f"Warning: {w}\n"
    summary = f"{warn_prefix}CSV written to {file_path}\nRows: {len(df)}, Columns: {len(df.columns)}{source_part}{range_line}\nPreview:\n{preview}"
    return file_path, summary
