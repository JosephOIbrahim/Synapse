"""docs/status.md says which version it describes; a stale page fails."""
import re
from pathlib import Path

_ROOT = Path(__file__).resolve().parent.parent


def _code_version():
    init = (_ROOT / "python" / "synapse" / "__init__.py").read_text(encoding="utf-8-sig")
    return re.search(r'__version__\s*=\s*"([^"]+)"', init).group(1)


def test_status_page_describes_the_code_version():
    page = (_ROOT / "docs" / "status.md").read_text(encoding="utf-8")
    said = re.findall(r"This page describes SYNAPSE v(\d+\.\d+\.\d+)\b", page)
    version = _code_version()
    assert said == [version], (
        "docs/status.md describes %s but the code is %s: check the page, then update it"
        % (said or "no version", version))
    assert "releases/v%s.md" % version in page
