"""Tests for scan-inbox.py output path resolution (spec §3.3 rule 2)."""
import importlib.util
from datetime import datetime
from pathlib import Path

SCAN_PATH = Path(__file__).resolve().parent.parent / "scan-inbox.py"


def _load_scan_module():
    spec = importlib.util.spec_from_file_location("scan_inbox", SCAN_PATH)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_default_output_lands_in_tools_repo_tmp_not_cwd():
    mod = _load_scan_module()
    out = mod.resolve_output_path(None, now=datetime(2026, 6, 11, 9, 30, 0))
    assert out == SCAN_PATH.parent / "tmp" / "inbox-scan-20260611-093000.md"
    assert out.is_absolute()


def test_explicit_output_passes_through():
    mod = _load_scan_module()
    out = mod.resolve_output_path("/tmp/x/report.md")
    assert out == Path("/tmp/x/report.md")


def test_bare_filename_output_does_not_crash(tmp_path, monkeypatch):
    # 既有 bug:os.makedirs(os.path.dirname("bare.md")) == os.makedirs("") → crash
    mod = _load_scan_module()
    monkeypatch.chdir(tmp_path)
    out = mod.resolve_output_path("bare.md")
    out.parent.mkdir(parents=True, exist_ok=True)  # 不應 raise
    assert out == Path("bare.md")
