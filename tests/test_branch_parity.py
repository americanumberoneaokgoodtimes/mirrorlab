"""The page and the backend each list the analysis branches in several places. Keep the lists in step."""

import re
from pathlib import Path

PAGE = (Path(__file__).resolve().parent.parent / "index.html").read_text(encoding="utf-8")


def _block(start: str, end: str) -> str:
    at = PAGE.index(start)
    return PAGE[at:PAGE.index(end, at + len(start))]


def _analysis(M) -> set[str]:
    return {b for b in M.KNOWN_BRANCHES if not b.startswith("OUT_")}


def test_the_page_can_select_exactly_the_known_branches(M):
    select = _block("function collectSelectedBranchesAndParams()", "getSamplingSettings()")
    assert set(re.findall(r"branches\.push\('([A-Z0-9_]+)'\)", select)) == M.KNOWN_BRANCHES
    for checkbox in re.findall(r"\$\('(chk-[a-z0-9-]+)'\)", select):
        assert f'id="{checkbox}"' in PAGE, checkbox


def test_both_method_tables_cover_every_analysis_branch(M):
    assert set(M.BRANCH_METHODS_PYTHON) == _analysis(M)
    browser = _block("const BRANCH_METHODS_BROWSER = {", "};")
    assert set(re.findall(r"^\s*(B\d+_[A-Z0-9_]+):", browser, re.M)) == _analysis(M)


def test_profile_import_restores_every_branch(M):
    load = _block("function importSessionProfile(", "OUT_COMPOSITE_VID: 'chk-compvid'") + "OUT_COMPOSITE_VID: "
    assert set(re.findall(r"\b((?:B\d+|OUT)_[A-Z0-9_]+):", load)) == M.KNOWN_BRANCHES


def test_every_analysis_branch_is_compared_or_excluded_on_purpose(M):
    assert set(M.COMPARISON_PRIORITY) | set(M.COMPARISON_EXCLUDED) == _analysis(M)
    assert not set(M.COMPARISON_PRIORITY) & set(M.COMPARISON_EXCLUDED)


def test_both_engines_compare_in_the_same_order(M):
    listed = re.search(r"compositeRightId = \(T_n >= 2 && \[([^\]]*)\]", PAGE).group(1)
    browser = [int(n) for n in re.findall(r"'b(\d+)_", listed)]
    assert browser == [int(b[1:b.index("_")]) for b in M.COMPARISON_PRIORITY]
