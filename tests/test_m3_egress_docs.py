"""M3-D (studio-operable, report §4.5 + §5 item 10a/10b): egress + key docs.

DOC-1-style conformance: docs/studio/EGRESS.md answers the
what-leaves-the-building question, and these pins keep it true — a new
remote-egress call site in first-party code fails CI until the doc is
updated; the key-provisioning facts and the fingerprint artifacts both
docs and the doctor depend on are pinned against drift.

Headless, zero-hou, zero-Qt — deliberately imports NO handler or panel
module (text reads + importlib-spec loads only).
"""

import ast
import importlib.util
import ipaddress
import re
import sys
import types
from pathlib import Path

import pytest

_ROOT = Path(__file__).resolve().parent.parent
_PKG = _ROOT / "python" / "synapse"


def _read(rel):
    return (_ROOT / rel).read_text(encoding="utf-8")


def test_egress_doc_exists_and_names_the_endpoint():
    doc = _read("docs/studio/EGRESS.md")
    provider_src = _read("python/synapse/panel/providers/anthropic_provider.py")
    m = re.search(r'_API_HOST\s*=\s*"([^"]+)"', provider_src)
    assert m, "anthropic_provider.py no longer defines _API_HOST — update this pin"
    host = m.group(1)
    assert host == "api.anthropic.com"
    assert host in doc


def test_remote_egress_sites_are_frozen():
    """A new remote-egress site fails here until EGRESS.md is updated."""
    https_sites = set()
    anthropic_sites = set()
    for py in _PKG.rglob("*.py"):
        rel = py.relative_to(_PKG).as_posix()
        if rel.startswith("_vendor/"):
            continue
        text = py.read_text(encoding="utf-8", errors="ignore")
        if re.search(r"\bHTTPSConnection\b", text):
            https_sites.add(rel)
        if re.search(r"\bAnthropic\(", text):
            anthropic_sites.add(rel)
    _known = {
        "panel/providers/anthropic_provider.py",
        "panel/providers/gemini_provider.py",
        "panel/providers/nemotron_provider.py",
        # V3 capability probe (2026-07-28). Adds NO new host — it reaches the
        # same three, read-only, via GET list endpoints with empty bodies.
        # Documented in EGRESS.md under "The capability-probe lane".
        "panel/providers/probe.py",
        # M4: selected model metadata, bounded GET and model-name-only POST.
        "panel/providers/metadata_probes.py",
        # Existing J2 metadata path, now detected through constructor aliases.
        "panel/providers/ollama_provider.py",
        # Separate opt-in shadow request; documented payload/permission lane.
        "jev/adapter.py",
    }
    assert https_sites == _known, (
        f"New raw-HTTPS egress site(s): {https_sites - _known} "
        "— document in docs/studio/EGRESS.md, then extend this pin."
    )
    allowed = {"model_access.py"}
    assert anthropic_sites == allowed, (
        f"New Anthropic() construction site(s): {anthropic_sites - allowed} "
        "— document in docs/studio/EGRESS.md, then extend this pin."
    )


def test_egress_doc_covers_all_three_lanes():
    doc = _read("docs/studio/EGRESS.md")
    for marker in ("claude_worker", "agent_loop", "router"):
        assert marker in doc, f"EGRESS.md missing the {marker} lane"
    assert "plaintext" in doc  # the encryption-doesn't-bound-egress caveat


def test_deployment_doc_has_key_provisioning():
    doc = _read("docs/studio/DEPLOYMENT.md")
    assert "SYNAPSE_ENCRYPTION_KEY" in doc
    assert "single-seat" in doc.lower()
    assert "key.fingerprint" in doc


def test_fingerprint_artifacts_pinned(tmp_path):
    """Pin the exact artifacts the docs + doctor check depend on."""
    crypto = pytest.importorskip("synapse.core.crypto")
    fp = crypto.key_fingerprint(b"x")
    assert re.fullmatch(r"[0-9a-f]{8}", fp)

    # Load store.py standalone (importlib-spec idiom, test_store_key_escrow precedent)
    spec = importlib.util.spec_from_file_location(
        "synapse.memory.store", _PKG / "memory" / "store.py"
    )
    store_mod = sys.modules.get("synapse.memory.store")
    if store_mod is None:
        store_mod = importlib.util.module_from_spec(spec)
        sys.modules["synapse.memory.store"] = store_mod
        spec.loader.exec_module(store_mod)
    store = store_mod.MemoryStore(storage_dir=tmp_path, background_load=False)
    assert store._keyfp_file.name == "key.fingerprint"


# ---------------------------------------------------------------------------
# Every outside address in first-party code is on the page, however the code
# connects (HTTPSConnection, urllib, an SDK, a subprocess, a link).
# ---------------------------------------------------------------------------

_SKIP_TOP = {"tests", "harness", "attic", "spikes"}   # not part of the product
_SKIP_PARTS = {"_vendor", "node_modules", "tests", "site-packages", "__pycache__"}
_TEXT_CODE = {".pypanel", ".shelf", ".xml", ".js", ".ts", ".ps1", ".bat", ".cmd",
              ".sh", ".iss", ".toml", ".c", ".cpp", ".cs", ".rs"}
_URL = re.compile(r"\b(?:https?|wss?|ftps?)://(\[[^\]]*\]|[^\s/'\"\\)<>,`?#;]+)", re.I)
# A host written without a scheme, as a whole string: "api.example.com".
_BARE_HOST = re.compile(
    r"(?:[a-z0-9-]+\.)+(?:com|net|org|io|ai|dev|app|co|cloud|info|gov|edu|us|uk|de|eu|fr|jp|cn|ru|"
    r"tech|xyz|tv|me)(?::\d+)?", re.I)


def _code_strings(path):
    """The strings of one file. Python: every literal except docstrings."""
    text = path.read_text(encoding="utf-8-sig", errors="ignore")
    if path.suffix not in (".py", ".pyw"):
        return [text]
    tree = ast.parse(text)
    docstrings = {
        id(node.body[0].value) for node in ast.walk(tree)
        if isinstance(node, (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef))
        and node.body and isinstance(node.body[0], ast.Expr)
        and isinstance(node.body[0].value, ast.Constant)
    }
    out = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Constant) and id(node) not in docstrings:
            if isinstance(node.value, str):
                out.append(node.value)
            elif isinstance(node.value, bytes):
                out.append(node.value.decode("utf-8", "ignore"))
    return out


def _outside_host(raw):
    """The host of an outside address, or None for this machine and templates."""
    host = raw.split("@")[-1].lower().rstrip(".:")
    if host.startswith("["):
        host = host[1:].split("]")[0]
    elif host.count(":") == 1:
        host = host.split(":")[0]
    if not host or any(ch in host for ch in "{}%$*"):
        return None
    if host == "localhost" or host.endswith(".localhost"):
        return None
    try:
        ip = ipaddress.ip_address(host)
    except ValueError:
        return host
    return None if (ip.is_loopback or ip.is_unspecified) else host


def _hosts_in(strings):
    found = set()
    for text in strings:
        raw = [m.group(1) for m in _URL.finditer(text)]
        if _BARE_HOST.fullmatch(text):
            raw.append(text)
        found.update(filter(None, map(_outside_host, raw)))
    return found


def _addresses_in_code():
    sites = {}
    for path in sorted(_ROOT.rglob("*")):
        rel = path.relative_to(_ROOT)
        parts = rel.parts
        if (parts[0] in _SKIP_TOP or _SKIP_PARTS.intersection(parts[:-1])
                or any(p.startswith(".") for p in parts) or not path.is_file()):
            continue
        help_page = parts[:2] == ("docs", "help") and path.suffix == ".html"
        if parts[0] == "docs" and not help_page:
            continue
        pins = parts[0] == "installer" and path.name.endswith(".lock.json")     # what a build fetches
        if not (help_page or pins or path.suffix in _TEXT_CODE | {".py", ".pyw"}):
            continue
        for host in _hosts_in(_code_strings(path)):
            sites.setdefault(host, []).append(rel.as_posix())
    return sites


def test_the_address_scan_sees_every_way_of_connecting():
    strings = ['https://a.example.com:8443/x', 'b.example.io', 'wss://c.example.net',
               'git+https://user@d.example.org/r.git', 'http://127.0.0.1:9999/x',
               'https://{host}/v1', 'memory.jsonl', 'hou.node']
    assert _hosts_in(strings) == {"a.example.com", "b.example.io", "c.example.net", "d.example.org"}


def test_every_outside_address_in_the_code_is_on_the_page():
    doc = _read("docs/studio/EGRESS.md").lower()
    sites = _addresses_in_code()
    assert "api.anthropic.com" in sites and "api.atlas.worldlabs.ai" in sites and "www.python.org" in sites   # the scan ran
    missing = {host: files for host, files in sites.items()
               if not re.search(r"(?<![\w.-])%s(?![\w-]|\.\w)" % re.escape(host), doc)}
    assert not missing, "outside addresses not listed in docs/studio/EGRESS.md: %r" % missing
