import pytest

import srvctl.actions as actions
from srvctl.actions import ActionFlow
from srvctl.collectors.blockdev import Disk, Eligibility
from srvctl.model import RaidArray

TB = 1000204886016
FULL_KCONFIG = {opt: "y" for opt in ("CONFIG_MD", "CONFIG_BLK_DEV_MD", "CONFIG_MD_RAID0", "CONFIG_MD_RAID1",
                                     "CONFIG_MD_RAID456", "CONFIG_MD_RAID10")}


@pytest.fixture(autouse=True)
def kconfig(monkeypatch):
    monkeypatch.setattr(actions, "load_kconfig", lambda: dict(FULL_KCONFIG))


def disk(name, ok=True, reason=""):
    return Eligibility(disk=Disk(name=name, path="/dev/" + name, size=TB), ok=ok, reason=reason)


ELIGIBLE = [disk("sda", False, "system disk (holds /)"), disk("sdb"), disk("sdc")]
MIRROR = RaidArray(name="md0", level="raid1", state="active", members=["sdb", "sdc"], bitmap="UU")


class Runner:
    def __init__(self, fail_on=None):
        self.calls = []
        self.fail_on = fail_on

    def __call__(self, argv, timeout=5.0):
        self.calls.append(list(argv))
        if self.fail_on is not None and len(self.calls) == self.fail_on:
            return 1, "", "boom"
        return 0, "", ""


class SyncThread:
    def __init__(self, target, daemon=None):
        self.target = target

    def start(self):
        self.target()


def create_flow(root=True):
    flow = ActionFlow("create", None, [], ELIGIBLE, root=root)
    flow.form.widget("disks").cursor = 1
    flow.form.widget("disks").toggle()
    flow.form.widget("disks").move(1)
    flow.form.widget("disks").toggle()
    flow.form.widget("mount").value = "/srv/data"
    return flow


def test_create_flow_builds_plan():
    flow = create_flow()
    assert flow.state == "form"
    values = flow.form.values()
    assert values["level"] == "raid1" and values["fs"] == "ext4"
    flow.submit_form()
    assert flow.state == "plan"
    assert "mdadm --create" in flow.plan_text
    assert flow.plan.confirm_tokens == ["sdb", "sdc"]


def test_create_without_eligible_disks():
    flow = ActionFlow("create", None, [], [disk("sda", False, "system disk")], root=True)
    assert flow.state == "message"
    assert "no usable disks" in flow.message


def test_create_kernel_missing(monkeypatch):
    config = dict(FULL_KCONFIG)
    del config["CONFIG_MD_RAID1"]
    monkeypatch.setattr(actions, "load_kconfig", lambda: config)
    flow = create_flow()
    flow.submit_form()
    assert flow.state == "message"
    assert "CONFIG_MD_RAID1" in flow.message


def test_no_array_selected_hint():
    flow = ActionFlow("scrub", None, [MIRROR], ELIGIBLE, root=True)
    assert flow.state == "message"
    assert "select an array first" in flow.message


def test_target_vanished_blocks_plan():
    flow = ActionFlow("remove", "md0:sdb", [], ELIGIBLE, root=True)
    assert flow.state == "message"
    assert "no longer exists" in flow.message


def test_remove_flow_goes_straight_to_plan():
    flow = ActionFlow("remove", "md0:sdb", [MIRROR], ELIGIBLE, root=True)
    assert flow.state == "plan"
    assert flow.plan.confirm_tokens == ["sdb"]


def test_confirm_accepts_dev_prefix_and_commas():
    flow = create_flow()
    flow.submit_form()
    flow.proceed()
    assert flow.state == "confirm"
    assert flow.confirm("/dev/sdb, sdc") is True
    assert flow.state == "running"


def test_confirm_mismatch_stays():
    flow = create_flow()
    flow.submit_form()
    flow.proceed()
    assert flow.confirm("sdb") is False
    assert flow.state == "confirm"
    assert flow.message == "didn't match \u2014 nothing was changed"


def test_restart_confirm_y_and_critical():
    flow = ActionFlow("restart", "nginx", [], [], root=True, services=["nginx", "sshd"])
    assert flow.state == "plan"
    flow.proceed()
    assert flow.confirm("y") is True
    critical = ActionFlow("restart", "sshd", [], [], root=True, services=["nginx", "sshd"])
    critical.proceed()
    assert critical.confirm("y") is False
    assert critical.confirm("sshd") is True


def test_restart_vanished_service():
    flow = ActionFlow("restart", "nginx", [], [], root=True, services=["sshd"])
    assert flow.state == "message"
    assert "no longer exists" in flow.message


def test_not_root_never_runs():
    runner = Runner()
    flow = create_flow(root=False)
    flow.submit_form()
    flow.proceed()
    assert flow.state == "message"
    assert flow.message == "run srvctl with sudo to do this \u2014 nothing was changed"
    flow.start(runner=runner, thread_factory=SyncThread)
    assert runner.calls == []


def test_quit_blocked_while_running():
    flow = create_flow()
    flow.submit_form()
    flow.proceed()
    flow.confirm("sdb sdc")
    assert flow.can_quit() is False
    assert flow.cancel() is False


def test_cancel_before_run_has_no_side_effects():
    runner = Runner()
    for stage in ("form", "plan", "confirm"):
        flow = create_flow()
        if stage != "form":
            flow.submit_form()
        if stage == "confirm":
            flow.proceed()
        assert flow.state == stage
        assert flow.can_quit() is True
        assert flow.cancel() is True
        flow.start(runner=runner, thread_factory=SyncThread)
    assert runner.calls == []


def test_run_result_reports_failure():
    runner = Runner(fail_on=2)
    flow = ActionFlow("remove", "md0:sdb", [MIRROR], ELIGIBLE, root=True)
    flow.proceed()
    flow.confirm("sdb")
    flow.start(runner=runner, thread_factory=SyncThread)
    assert flow.state == "result"
    assert flow.result.ok is False
    text = "\n".join(flow.lines)
    assert "step 2" in text and "failed" in text


def test_stop_request_reaches_executor():
    runner = Runner()
    flow = ActionFlow("remove", "md0:sdb", [MIRROR], ELIGIBLE, root=True)
    flow.proceed()
    flow.confirm("sdb")
    flow.request_stop()
    flow.start(runner=runner, thread_factory=SyncThread)
    assert flow.result.stopped is True
    assert len(runner.calls) == 1


def test_level_follows_chosen_count_until_user_picks():
    flow = ActionFlow("create", None, [], ELIGIBLE + [disk("sdd")], root=True)
    disks = flow.form.widget("disks")
    for _ in range(3):
        disks.toggle()
        disks.move(1)
    flow.sync_level()
    assert flow.form.widget("level").value == "raid5"
    flow.form.widget("level").set("raid1")
    flow.level_touched = True
    disks.toggle()
    flow.sync_level()
    assert flow.form.widget("level").value == "raid1"


def test_confirm_rechecks_disks_before_running():
    swapped = [disk("sda", False, "system disk (holds /)"), disk("sdb"), disk("sdc", False, "has partitions")]
    flow = ActionFlow("create", None, [], ELIGIBLE, root=True, refresh=lambda: ([], swapped))
    flow.form.widget("disks").cursor = 1
    flow.form.widget("disks").toggle()
    flow.form.widget("disks").move(1)
    flow.form.widget("disks").toggle()
    flow.submit_form()
    flow.proceed()
    assert flow.confirm("sdb sdc") is False
    assert flow.state == "message"
    assert "changed" in flow.message and "nothing was changed" in flow.message


def test_confirm_recheck_unchanged_runs():
    flow = ActionFlow("remove", "md0:sdb", [MIRROR], ELIGIBLE, root=True, refresh=lambda: ([MIRROR], ELIGIBLE))
    flow.proceed()
    assert flow.confirm("sdb") is True
    assert flow.state == "running"


def test_confirm_recheck_array_gone():
    flow = ActionFlow("remove", "md0:sdb", [MIRROR], ELIGIBLE, root=True, refresh=lambda: ([], ELIGIBLE))
    flow.proceed()
    assert flow.confirm("sdb") is False
    assert "no longer exists" in flow.message
