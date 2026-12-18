import curses

import pytest

import srvctl.app as app_mod
from srvctl.app import App, flow_lines
from srvctl.collectors.blockdev import Disk, Eligibility
from srvctl.config import AppConfig
from srvctl.model import ServiceEntry, ServiceReport
from tests.fixtures_snapshot import _snapshot

ESC, CTRL_C, ENTER = 27, 3, 10
DISKS = [Eligibility(Disk(name="sda", size=2 * 10**12), False, "system disk (holds /)"),
         Eligibility(Disk(name="sdg", size=10**12), True, ""),
         Eligibility(Disk(name="sdh", size=10**12), True, "")]


@pytest.fixture
def app(monkeypatch):
    monkeypatch.setattr(app_mod, "list_disks", lambda runner=None, md_members=None: list(DISKS))
    monkeypatch.setattr(app_mod, "is_root", lambda: True)
    monkeypatch.setattr(app_mod.actions, "load_kconfig", lambda: None)
    a = App(AppConfig(), color=False)
    snap = _snapshot()
    cron = ServiceEntry(name="cronie", runlevel="default", state="started")
    bad = snap.slow.services.bad[0]
    snap.slow.services = ServiceReport(available=True, entries=[bad, cron], bad=[bad])
    a.snapshot = snap
    return a


def keys(app, *seq):
    result = True
    for k in seq:
        result = app.handle_key(ord(k) if isinstance(k, str) else k)
    return result


def test_number_keys_switch_tabs(app):
    keys(app, "4")
    assert app.tab == "services"
    keys(app, "6", curses.KEY_RIGHT)
    assert app.tab == "overview"
    keys(app, curses.KEY_LEFT)
    assert app.tab == "errors"


def test_r_means_refresh_on_overview_restart_on_services(app):
    keys(app, "r")
    assert app.flow is None
    keys(app, "4", "r")
    assert app.flow is not None
    assert (app.flow.kind, app.flow.target) == ("restart", "sshd")


def test_action_keys_open_flows(app):
    keys(app, "2", "s")
    assert (app.flow.kind, app.flow.target) == ("scrub", "md0")
    keys(app, ESC, "j", "x")
    assert (app.flow.kind, app.flow.target) == ("remove", "md0:sdb")
    keys(app, ESC, "c")
    assert app.flow.kind == "create"
    assert app.flow.state == "form"


def test_esc_cancels_flow_not_app(app):
    keys(app, "2", "c")
    assert keys(app, ESC) is True
    assert app.flow is None


def test_esc_does_not_quit(app):
    assert keys(app, ESC) is True
    assert keys(app, "q") is False


def test_q_ignored_while_running(app):
    keys(app, "4", "r")
    app.flow.state = "running"
    assert keys(app, "q") is True
    assert app.flow is not None
    keys(app, CTRL_C)
    assert app.flow.stop_requested is True


def test_resize_keeps_flow_state(app):
    keys(app, "2", "c", " ")
    flow = app.flow
    chosen = flow.form.widget("disks").chosen()
    assert chosen == ["sdg"]
    keys(app, curses.KEY_RESIZE)
    assert app.flow is flow
    assert flow.form.widget("disks").chosen() == chosen


def test_create_form_keys_reach_plan_and_sudo_message(app, monkeypatch):
    monkeypatch.setattr(app_mod, "is_root", lambda: False)
    keys(app, "2", "c", " ", curses.KEY_DOWN, " ")
    assert app.flow.form.widget("disks").chosen() == ["sdg", "sdh"]
    keys(app, "\t")
    assert app.flow.form.focus == "level"
    keys(app, ENTER)
    assert app.flow.state == "plan"
    keys(app, ENTER)
    assert app.flow.state == "message"
    assert "sudo" in app.flow.message


def test_confirm_typing_starts_run(app, monkeypatch):
    started = []
    monkeypatch.setattr(app_mod.ActionFlow, "start", lambda self, **kw: started.append(self.kind))
    keys(app, "4", "j", "r")  # cronie: plain y
    assert app.flow.target == "cronie"
    keys(app, ENTER)
    assert app.flow.state == "confirm"
    keys(app, "n", ENTER)
    assert app.flow.state == "confirm" and started == []
    keys(app, "y", ENTER)
    assert app.flow.state == "running"
    assert started == ["restart"]


def test_ctrl_c_outside_flow_quits(app):
    assert keys(app, CTRL_C) is False


def test_flow_lines_per_state(app):
    keys(app, "2", "c")
    texts = " ".join(t for t, _ in flow_lines(app.flow, ""))
    assert "sda" in texts and "system disk" in texts
    app.flow.state = "message"
    app.flow.message = "hello"
    assert ("hello", "") in flow_lines(app.flow, "") or any("hello" in t for t, _ in flow_lines(app.flow, ""))


def test_main_uses_raw_mode(monkeypatch):
    """Ctrl-C must arrive as a key, not as SIGINT to the running mkfs/mdadm child."""
    import srvctl.tui as tui

    calls = []

    class FakeScreen:
        def keypad(self, flag):
            pass

        def timeout(self, ms):
            pass

        def getch(self):
            return ord("q")

    class FakeWorker:
        def start(self):
            pass

        def stop(self):
            pass

        def get(self):
            return None

    monkeypatch.setattr(tui.curses, "raw", lambda: calls.append("raw"))
    monkeypatch.setattr(tui.curses, "curs_set", lambda n: None)
    monkeypatch.setattr(tui.time, "sleep", lambda s: None)
    dash = tui.Dashboard(AppConfig(), color=False)
    snap = _snapshot()
    monkeypatch.setattr(dash, "_init_colors", lambda: None)
    monkeypatch.setattr(dash.snapshotter, "fast", lambda: snap)
    monkeypatch.setattr(dash, "_draw", lambda: None)
    dash.worker = FakeWorker()
    dash._main(FakeScreen())
    assert calls == ["raw"]


def test_vanished_selection_reports_instead_of_retargeting(app):
    keys(app, "2", "j")  # md0:sdb
    assert app.selections["raid"].key == "md0:sdb"
    app.snapshot.raid = [a for a in app.snapshot.raid if a.name != "md0"]
    keys(app, "R")
    assert app.flow.target == "md0:sdb"
    assert app.flow.state == "message"
    assert "no longer exists" in app.flow.message


def test_fit_lines_pins_warnings_and_prompt():
    from srvctl.app import fit_lines

    lines = [("title", "")] + [("step %d" % i, "") for i in range(25)] + [
        ("  ! ALL DATA on /dev/sdb will be destroyed", "warn"), ("", ""), ("Type sdb sdc to go ahead: _", "accent"),
        ("didn't match", "warn"), ("Enter confirm", "dim")]
    shown = fit_lines(lines, 20, "confirm")
    texts = [t for t, _ in shown]
    assert len(shown) == 20
    assert texts[0] == "title"
    assert "hidden" in texts[1]
    assert texts[-5:] == [t for t, _ in lines[-5:]]
    running = fit_lines(lines, 20, "running")
    assert [t for t, _ in running] == [t for t, _ in lines[-20:]]
    short = lines[:5]
    assert fit_lines(short, 20, "plan") == short


def test_ctrl_c_does_not_close_result(app):
    keys(app, "4", "r")
    app.flow.state = "result"
    keys(app, CTRL_C)
    assert app.flow is not None
    keys(app, ESC)
    assert app.flow is None


def test_q_while_running_says_why(app):
    keys(app, "4", "r")
    app.flow.state = "running"
    keys(app, "q")
    texts = [t for t, _ in flow_lines(app.flow, "")]
    assert "can't quit while steps run" in texts


def test_only_executor_failure_lines_are_red(app):
    keys(app, "4", "r")
    flow = app.flow
    flow.state = "result"
    flow.lines = ["[1/2] make filesystem", "    0 inodes failed to allocate (none)", "step 2 (mount it) failed: exit 32: busy",
                  "error: something broke"]
    tags = dict(flow_lines(flow, ""))
    assert tags["    0 inodes failed to allocate (none)"] == ""
    assert tags["step 2 (mount it) failed: exit 32: busy"] == "crit"
    assert tags["error: something broke"] == "crit"


def test_arrows_select_disks_when_no_arrays(app):
    app.snapshot.raid = []
    keys(app, "2", curses.KEY_DOWN)
    assert app.selections["raid"].key == "disk:sdg"
    keys(app, "c")
    assert app.flow.kind == "create"
    assert app.flow.form.widget("disks").chosen() == ["sdg"]


def test_create_with_unusable_disk_selected_ticks_nothing(app):
    app.snapshot.raid = []
    keys(app, "2", "c")  # selection on sda, the system disk
    assert app.flow.form.widget("disks").chosen() == []


def test_array_actions_with_disk_selected_ask_for_array(app):
    app.snapshot.raid = []
    keys(app, "2", "s")
    assert app.flow.state == "message"
    assert "select an array first" in app.flow.message


def test_scroll_stops_when_end_visible(app):
    app.body_h = 20
    for _ in range(50):
        keys(app, "5", curses.KEY_DOWN)  # gentoo tab: a few lines, nothing selectable
    assert app.offsets["gentoo"] == 0
