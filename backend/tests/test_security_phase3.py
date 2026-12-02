"""
Regression tests for Phase-3 security remediations:
  - RCE-01: df.eval() / formula_col uses numexpr engine (no arbitrary Python)
  - XSS-01: SVG sanitizer uses xml.etree parser, not regex
  - (NotebookView / UpdateBanner DOMPurify coverage lives in the Jest suite)
"""
import io
import pytest


# ─────────────────────────────────────────────────────────────────────────────
# RCE-01  formula_col — numexpr engine blocks arbitrary code execution
# ─────────────────────────────────────────────────────────────────────────────

@pytest.fixture()
def sample_df():
    import pandas as pd
    return pd.DataFrame({"a": [1, 2, 3], "b": [4, 5, 6]})


def _formula_col(df, formula: str, new_col: str):
    """Thin helper so tests don't need to build the full op-dict manually."""
    from transformations import DataTransformer
    return DataTransformer._formula_col(df, {"col_name": new_col, "formula": formula})


def test_formula_col_basic_arithmetic(sample_df):
    """Safe arithmetic formula produces the correct column."""
    result = _formula_col(sample_df.copy(), formula="a + b", new_col="c")
    assert list(result["c"]) == [5, 7, 9]


def test_formula_col_multiplication(sample_df):
    result = _formula_col(sample_df.copy(), formula="a * 2", new_col="double_a")
    assert list(result["double_a"]) == [2, 4, 6]


@pytest.mark.parametrize("bad_formula", [
    "__import__('os').system('id')",
    "getattr(__builtins__, 'eval')('1+1')",
    "globals()['__builtins__'].__import__('os')",
    "__class__.__mro__",
    "exec('import os')",
    "open('/etc/passwd').read()",
    "os.path.exists('/')",
    "sys.exit()",
    "locals()",
])
def test_formula_col_blocks_forbidden_tokens(sample_df, bad_formula):
    """Formulas containing forbidden tokens must raise ValueError."""
    with pytest.raises(ValueError, match="forbidden token"):
        _formula_col(sample_df.copy(), formula=bad_formula, new_col="x")


def test_formula_col_rejects_nonexistent_column(sample_df):
    """References to columns that don't exist raise ValueError, not AttributeError."""
    with pytest.raises(ValueError):
        _formula_col(sample_df.copy(), formula="a + nonexistent_col", new_col="x")


def test_formula_col_rejects_invalid_col_name(sample_df):
    """Column names with special characters are rejected before eval."""
    import pandas as pd
    df = sample_df.copy()
    df["bad col!"] = 99
    with pytest.raises(ValueError, match="invalid column name"):
        _formula_col(df, formula="a + 1", new_col="x")


# ─────────────────────────────────────────────────────────────────────────────
# XSS-01  _sanitize_svg — xml.etree parser strips dangerous content
# ─────────────────────────────────────────────────────────────────────────────

def _sanitize(svg_str: str) -> str:
    from routers.branding import _sanitize_svg
    return _sanitize_svg(svg_str.encode()).decode()


def test_svg_strips_script_element():
    svg = '<svg xmlns="http://www.w3.org/2000/svg"><script>alert(1)</script><rect/></svg>'
    out = _sanitize(svg)
    assert "<script" not in out
    assert "alert" not in out


def test_svg_strips_nested_script():
    svg = '<svg xmlns="http://www.w3.org/2000/svg"><g><script>evil()</script></g></svg>'
    out = _sanitize(svg)
    assert "<script" not in out


def test_svg_strips_on_event_attributes():
    svg = '<svg xmlns="http://www.w3.org/2000/svg"><rect onload="alert(1)" width="10" height="10"/></svg>'
    out = _sanitize(svg)
    assert "onload" not in out
    assert "alert" not in out
    assert "width" in out  # safe attrs preserved


def test_svg_strips_onclick():
    svg = '<svg xmlns="http://www.w3.org/2000/svg"><circle onclick="steal()" r="5"/></svg>'
    out = _sanitize(svg)
    assert "onclick" not in out


def test_svg_strips_javascript_href():
    svg = '<svg xmlns="http://www.w3.org/2000/svg"><a href="javascript:alert(1)"><text>click</text></a></svg>'
    out = _sanitize(svg)
    assert "javascript:" not in out


def test_svg_allows_https_href():
    svg = '<svg xmlns="http://www.w3.org/2000/svg"><a href="https://example.com"><text>safe</text></a></svg>'
    out = _sanitize(svg)
    assert "https://example.com" in out


def test_svg_strips_foreignobject():
    svg = '<svg xmlns="http://www.w3.org/2000/svg"><foreignObject><body xmlns="http://www.w3.org/1999/xhtml"><script>x()</script></body></foreignObject></svg>'
    out = _sanitize(svg)
    assert "foreignObject" not in out.lower()
    assert "<script" not in out


def test_svg_rejects_malformed():
    from routers.branding import _sanitize_svg
    with pytest.raises(ValueError, match="Invalid SVG"):
        _sanitize_svg(b"not xml at all <<< >>>")


def test_svg_clean_passthrough():
    """A clean SVG with no dangerous content is preserved intact."""
    svg = '<svg xmlns="http://www.w3.org/2000/svg" width="100" height="100"><rect fill="blue" width="100" height="100"/></svg>'
    out = _sanitize(svg)
    assert 'fill="blue"' in out
    assert "<rect" in out
