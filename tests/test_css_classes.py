"""T2.1: every utility class written in index.html's markup must exist in the inlined Tailwind CSS."""

import re
from pathlib import Path

PAGE = (Path(__file__).resolve().parent.parent / "index.html").read_text(encoding="utf-8")


def _css() -> str:
    return "\n".join(re.findall(r"<style[^>]*>(.*?)</style>", PAGE, re.S))


def _escape(token: str) -> str:
    return re.sub(r"([^A-Za-z0-9_-])", r"\\\1", token)


def _markup_tokens() -> set[str]:
    body = re.sub(r"<script[^>]*>.*?</script>", "", PAGE, flags=re.S)
    body = re.sub(r"<style[^>]*>.*?</style>", "", body, flags=re.S)
    tokens: set[str] = set()
    for attr in re.findall(r'\bclass="([^"]*)"', body):
        tokens.update(t for t in attr.split() if t)
    return tokens


def test_static_markup_classes_are_in_the_inlined_css():
    css = _css()
    missing = sorted(t for t in _markup_tokens() if "." + _escape(t) not in css and not _is_hook(t))
    assert not missing, f"classes with no CSS rule: {missing}"


def test_script_assigned_classes_are_in_the_inlined_css():
    """Literal `x.className = '...'` strings in the page script (no template interpolation)."""
    css = _css()
    scripts = "\n".join(re.findall(r"<script(?![^>]*\bsrc=)[^>]*>(.*?)</script>", PAGE, re.S))
    tokens: set[str] = set()
    for lit in re.findall(r"className\s*=\s*(?:'([^'\n$]*)'|\"([^\"\n$]*)\")", scripts):
        for part in lit:
            tokens.update(t for t in part.split() if t)
    missing = sorted(t for t in tokens if "." + _escape(t) not in css and not _is_hook(t))
    assert not missing, f"script classes with no CSS rule: {missing}"


def _is_hook(token: str) -> bool:
    """Marker classes used by scripts or selectors, not styled on their own."""
    return token in HOOK_CLASSES or ("." + token) in PAGE.replace("class=", "")


# Classes that are queried by script (`querySelector('.x')`) and carry no rule of their own.
HOOK_CLASSES = {"tab-panel", "group", "peer"}
