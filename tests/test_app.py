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
