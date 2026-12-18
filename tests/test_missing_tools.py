"""A plan that needs a command which is not installed is refused before anything runs."""

from srvctl import executor
from srvctl.actions import ActionFlow
from srvctl.collectors.blockdev import Disk, Eligibility
from srvctl.executor import execute, missing_tools, missing_tools_message
from srvctl.raidplan import Plan, Step, plan_create

TB = 1000204886016


def disk(name):
    return Eligibility(disk=Disk(name=name, path="/dev/" + name, size=TB), ok=True, reason="")


def without(monkeypatch, *absent):
    monkeypatch.setattr(executor, "find_tool", lambda cmd: cmd not in absent)


class FakeRunner:
    def __init__(self):
        self.calls = []

    def __call__(self, argv, timeout=5.0):
        self.calls.append(list(argv))
        return 0, "", ""


def xfs_plan():
    return plan_create("raid6", [disk(n) for n in ("sdb", "sdc", "sdd", "sde")], fs="xfs",
                       mountpoint="/srv/raid", md_name="md0")


def test_missing_mkfs_found(monkeypatch):
    without(monkeypatch, "mkfs.xfs")
    assert missing_tools(xfs_plan()) == ["mkfs.xfs"]


def test_nothing_missing(monkeypatch):
    without(monkeypatch)
    assert missing_tools(xfs_plan()) == []


def test_placeholder_lookups_count(monkeypatch):
    without(monkeypatch, "blkid")
    plan = Plan(title="t", steps=[Step("fstab", edit=("/etc/fstab", "UUID={UUID} /srv xfs defaults 0 2"))])
    assert missing_tools(plan) == ["blkid"]


def test_message_names_package():
    text = missing_tools_message(["mkfs.xfs"])
    assert "mkfs.xfs" in text
    assert "emerge --ask sys-fs/xfsprogs" in text
    assert "nothing was changed" in text


def test_executor_runs_no_step_when_a_tool_is_missing(monkeypatch):
    without(monkeypatch, "mkfs.xfs")
    runner = FakeRunner()
    lines = []
    result = execute(xfs_plan(), runner=runner, echo=lines.append)
    assert not result.ok
    assert runner.calls == []
    assert "sys-fs/xfsprogs" in result.output
    assert lines == [result.output]


def test_app_refuses_plan_when_a_tool_is_missing(monkeypatch):
    without(monkeypatch, "mkfs.ext4")
    flow = ActionFlow("create", None, [], [disk("sdb"), disk("sdc")], root=True)
    flow.form.widget("disks").checked = {0, 1}
    assert flow.form.values()["fs"] == "ext4"
    flow.submit_form()
    assert flow.plan is None
    assert flow.state != "plan"
    assert "sys-fs/e2fsprogs" in flow.message
