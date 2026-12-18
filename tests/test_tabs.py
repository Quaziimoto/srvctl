from srvctl.collectors.blockdev import Disk, Eligibility
from srvctl.config import AppConfig
from srvctl.model import RaidArray, ServiceEntry, ServiceReport, Snapshot, SlowReport
from srvctl.renderers import errors_text
from srvctl.tabs import (
    TAB_TITLES,
    TABS,
    Selection,
    disks_view,
    errors_view,
    gentoo_view,
    raid_view,
    services_view,
)
from tests.fixtures_snapshot import _snapshot

ELIG = [Eligibility(Disk(name="sda", size=2 * 10**12), False, "system disk (holds /)"),
        Eligibility(Disk(name="sdg", size=10**12), True, "")]


def test_tab_order():
    assert TABS == ("overview", "raid", "disks", "services", "gentoo", "errors")
    assert [TAB_TITLES[t] for t in TABS] == ["Overview", "RAID", "Disks", "Services", "Gentoo", "Errors"]


def test_raid_view_items():
    view = raid_view(_snapshot(), ELIG, 80)
    assert view.items == ["md0", "md0:sdb", "md0:sdc", "md1", "md1:sdd", "md1:sde", "md1:sdf",
                          "disk:sda", "disk:sdg"]
    assert len(view.item_rows) == len(view.items)
    assert view.lines[view.item_rows[0]][0].startswith("md0")
    texts = [t for t, _ in view.lines]
    assert any("sda" in t and "no: system disk (holds /)" in t for t in texts)
    assert any("sdg" in t and "usable" in t for t in texts)


def test_raid_view_no_arrays():
    view = raid_view(Snapshot(timestamp=1.0), ELIG, 80)
    assert "No arrays yet \u2014 press c to create one" in view.lines[0][0]
    assert view.items == ["disk:sda", "disk:sdg"]


def test_services_view_problems_first():
    snap = _snapshot()
    ok = ServiceEntry(name="cronie", runlevel="default", state="started")
    bad = snap.slow.services.bad[0]
    snap.slow.services = ServiceReport(available=True, entries=[ok, bad], bad=[bad])
    view = services_view(snap, 80)
    assert view.items[0] == "sshd"
    assert view.lines[view.item_rows[0]][1] == "crit"
    assert "cronie" in view.items


def test_services_view_unavailable():
    snap = _snapshot()
    snap.slow.services = ServiceReport(available=False, note="rc-status not found")
    view = services_view(snap, 80)
    assert view.lines == [("rc-status not found", "dim")]
    assert view.items == []


def test_disks_view_smart_and_mounts():
    view = disks_view(_snapshot(), [], AppConfig(), 80)
    texts = {t: tag for t, tag in view.lines}
    assert any(t.startswith("sdc") and tag == "crit" for t, tag in texts.items())
    assert any(t.startswith("/ ") for t in texts)


def test_selection_survives_reorder():
    sel = Selection()
    view = raid_view(_snapshot(), ELIG, 80)
    sel.sync(view)
    assert sel.key == "md0"
    sel.move(view, 3)
    assert sel.key == "md1"
    snap = _snapshot()
    snap.raid = [snap.raid[1], RaidArray(name="md2", level="raid1", members=["sdx"])] + [snap.raid[0]]
    reordered = raid_view(snap, ELIG, 80)
    sel.sync(reordered)
    assert sel.key == "md1"
    snap.raid = [a for a in snap.raid if a.name != "md1"]
    gone = raid_view(snap, ELIG, 80)
    old_index = reordered.items.index("md1")
    sel.sync(gone)
    assert sel.key == gone.items[min(old_index, len(gone.items) - 1)]
    sel.sync(raid_view(Snapshot(timestamp=1.0), [], 80))
    assert sel.key is None


def test_errors_view_matches_cli():
    snap = _snapshot()
    view = errors_view(snap, 200)
    assert [t for t, _ in view.lines] == errors_text(snap).splitlines()


def test_gentoo_view_has_sync_and_updates():
    texts = [t for t, _ in gentoo_view(_snapshot(), 80).lines]
    assert texts[0].startswith("Last sync")
    assert any("Pending @world updates: 3" in t for t in texts)


def test_views_fit_width():
    snap = _snapshot()
    for view in (raid_view(snap, ELIG, 80), disks_view(snap, [], AppConfig(), 80), services_view(snap, 80),
                 gentoo_view(snap, 80), errors_view(snap, 80)):
        assert all(len(text) <= 80 for text, _ in view.lines)


def test_views_before_slow_data():
    snap = _snapshot(loaded=False)
    snap.slow = None
    for view in (services_view(snap, 80), gentoo_view(snap, 80), errors_view(snap, 80),
                 disks_view(snap, [], AppConfig(), 80)):
        assert view.lines


def test_clamp_offset():
    from srvctl.tabs import clamp_offset

    assert clamp_offset(5, total=10, body_h=20) == 0
    assert clamp_offset(50, total=30, body_h=20) == 10
    assert clamp_offset(-3, total=30, body_h=20) == 0
    assert clamp_offset(4, total=30, body_h=20) == 4
