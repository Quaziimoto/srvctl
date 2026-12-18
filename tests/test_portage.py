import json
import os
import time

import srvctl.collectors.portage as portage
from srvctl.collectors.portage import (
    PortageCollector,
    find_cfg_updates,
    parse_emerge_pretend,
    parse_glsa,
    parse_timestamp_chk,
)

EMERGE = """
These are the packages that would be merged, in order:

Calculating dependencies... done!
[ebuild     U  ] sys-libs/glibc-2.41-r5::gentoo [2.41-r4::gentoo]
[ebuild     U  ] dev-lang/python-3.13.9::gentoo [3.13.8::gentoo]
[ebuild  N     ] app-misc/new-1.0::gentoo
[blocks B      ] app-misc/old ("app-misc/old" is blocking app-misc/new-1.0)

Total: 3 packages (2 upgrades, 1 new), Size of downloads: 120 MiB
"""


def test_sync_age():
    now = 1797552000.0  # 2026-12-18 00:00:00 UTC
    assert abs(parse_timestamp_chk("Tue, 15 Dec 2026 00:00:00 +0000", now) - 3.0) < 0.01


def test_sync_age_garbage():
    assert parse_timestamp_chk("nonsense", 0) is None


def test_emerge_pretend_count():
    assert parse_emerge_pretend(EMERGE) == 3


def test_glsa_ids():
    text = "This system is affected by the following GLSAs:\n202412-01\n202501-07\n"
    assert parse_glsa(text) == ["202412-01", "202501-07"]


def test_cfg_updates(tmp_path):
    (tmp_path / "ssh").mkdir()
    (tmp_path / "ssh" / "._cfg0000_sshd_config").write_text("x")
    (tmp_path / "fstab").write_text("x")
    assert find_cfg_updates(str(tmp_path)) == [str(tmp_path / "ssh" / "sshd_config")]


def test_glsa_unavailable_note(monkeypatch, tmp_path):
    monkeypatch.setattr(portage, "have", lambda cmd: cmd != "glsa-check")
    c = PortageCollector(cache_path=str(tmp_path / "p.json"), runner=lambda a, **k: (0, EMERGE, ""),
                         timestamp_path=str(tmp_path / "missing"), etc_root=str(tmp_path))
    r = c.collect()
    assert r.glsa is None
    assert "glsa-check unavailable — install app-portage/gentoolkit" in r.notes
    assert r.pending_updates == 3


def test_pending_updates_cached(monkeypatch, tmp_path):
    monkeypatch.setattr(portage, "have", lambda cmd: True)
    calls = []

    def runner(args, **kw):
        calls.append(args[0])
        return 0, EMERGE if args[0] == "emerge" else "", ""

    cache = tmp_path / "p.json"
    c = PortageCollector(ttl=3600, cache_path=str(cache), runner=runner,
                         timestamp_path=str(tmp_path / "missing"), etc_root=str(tmp_path))
    c.collect()
    c.collect()
    assert calls.count("emerge") == 1
    assert json.loads(cache.read_text())["pending_updates"] == 3


def test_quick_uses_cache_only(monkeypatch, tmp_path):
    monkeypatch.setattr(portage, "have", lambda cmd: True)
    c = PortageCollector(cache_path=str(tmp_path / "p.json"), runner=lambda a, **k: (_ for _ in ()).throw(AssertionError("ran")),
                         timestamp_path=str(tmp_path / "missing"), etc_root=str(tmp_path))
    r = c.collect(quick=True)
    assert r.pending_updates is None
