import pandas as pd
from local_datasource.formatters import format_csv_output


def test_format_csv_output(tmp_path):
    df = pd.DataFrame({"a": [1, 2, 3], "b": [4, 5, 6]})
    out = str(tmp_path / "test.csv")
    path, preview = format_csv_output(df, out)
    assert path == out
    assert "a,b" in preview


def test_format_csv_output_includes_date_range_and_full_lightweight_preview(tmp_path):
    df = pd.DataFrame({
        "date": [f"2026-01-{i:02d}" for i in range(1, 13)],
        "close": [100 + i for i in range(12)],
    })
    out = str(tmp_path / "series.csv")
    _, summary = format_csv_output(df, out)
    assert "Date range: 2026-01-01 ~ 2026-01-12" in summary
    assert "2026-01-12,111" in summary


def test_format_csv_output_truncates_large_table_to_five_rows(tmp_path):
    df = pd.DataFrame({
        "date": [f"2026-01-{i:02d}" for i in range(1, 26)],
        "close": list(range(25)),
    })
    out = str(tmp_path / "large.csv")
    _, summary = format_csv_output(df, out)
    assert "Date range: 2026-01-01 ~ 2026-01-25" in summary
    assert "2026-01-05" in summary
    assert "2026-01-06" not in summary


def test_format_csv_output_with_source_label(tmp_path):
    df = pd.DataFrame({"date": ["2026-01-01"], "close": [100.0]})
    out = str(tmp_path / "src.csv")
    _, summary = format_csv_output(df, out, source_label="yahoo (fallback, adj≈qfq)")
    assert "Rows: 1, Columns: 2, Source: yahoo (fallback, adj≈qfq)" in summary


def test_format_csv_output_without_source_label_unchanged(tmp_path):
    df = pd.DataFrame({"date": ["2026-01-01"], "close": [100.0]})
    out = str(tmp_path / "nosrc.csv")
    _, summary = format_csv_output(df, out)
    assert "Source:" not in summary
    assert "Rows: 1, Columns: 2\n" in summary
