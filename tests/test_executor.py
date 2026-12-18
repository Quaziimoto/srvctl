import os

import pytest

from srvctl.executor import FsOps, confirm, execute, render_plan, require_root
from srvctl.raidplan import Plan, Step


class FakeRunner:
    def __init__(self, results=None):
        self.calls = []
        self.results = results or {}

    def __call__(self, argv, timeout=5.0):
        self.calls.append(list(argv))
        return self.results.get(argv[0], (0, "", ""))


def three_step_plan(tmp_path):
    return Plan(title="t", device="/dev/md0", confirm_tokens=["sdb", "sdc"], steps=[
        Step("one", argv=["mdadm", "--create"]),
        Step("two", argv=["mkfs.ext4", "/dev/md0"]),
        Step("three", argv=["mount", "/srv"]),
    ])


def test_render_plan_lists_every_command_and_warning():
    plan = Plan(title="Create md0", device="/dev/md0", warnings=["ALL DATA on /dev/sdb will be destroyed"], steps=[
        Step("create", argv=["mdadm", "--create", "/dev/md0"]),
        Step("fstab", edit=("/etc/fstab", "UUID={UUID} /srv ext4 defaults,nofail 0 2")),
        Step("scrub", write=("/sys/block/md0/md/sync_action", "check")),
    ])
    text = render_plan(plan)
    assert "Create md0" in text
    assert "1. create\n     $ mdadm --create /dev/md0" in text
    assert "append to /etc/fstab: UUID={UUID} /srv ext4 defaults,nofail 0 2" in text
    assert "write 'check' to /sys/block/md0/md/sync_action" in text
    assert "ALL DATA on /dev/sdb will be destroyed" in text


def test_confirm_accepts_names_in_any_form():
    plan = Plan(title="t", confirm_tokens=["sdb", "sdc"])
    assert confirm(plan, input_fn=lambda prompt: "sdc sdb") is True
    assert confirm(plan, input_fn=lambda prompt: "/dev/sdb, /dev/sdc") is True


def test_confirm_mismatch_runs_nothing(tmp_path):
    plan = three_step_plan(tmp_path)
    runner = FakeRunner()
    assert confirm(plan, input_fn=lambda prompt: "sdb") is False
    assert confirm(plan, input_fn=lambda prompt: "yes") is False
    assert confirm(plan, input_fn=lambda prompt: "sdb sdc sdd") is False
    assert runner.calls == []


def test_confirm_ctrl_c():
    plan = Plan(title="t", confirm_tokens=["sdb"])

    def boom(prompt):
        raise KeyboardInterrupt

    def eof(prompt):
        raise EOFError

    assert confirm(plan, input_fn=boom) is False
    assert confirm(plan, input_fn=eof) is False


def test_executor_runs_in_order(tmp_path):
    runner = FakeRunner()
    result = execute(three_step_plan(tmp_path), runner=runner, fs_ops=FsOps())
    assert result.ok and result.done == [0, 1, 2] and result.failed is None
    assert [c[0] for c in runner.calls] == ["mdadm", "mkfs.ext4", "mount"]


def test_executor_stops_on_failure(tmp_path):
    runner = FakeRunner({"mkfs.ext4": (1, "", "mkfs: device busy")})
    result = execute(three_step_plan(tmp_path), runner=runner, fs_ops=FsOps())
    assert result.ok is False
    assert result.done == [0]
    assert result.failed == 1
    assert [c[0] for c in runner.calls] == ["mdadm", "mkfs.ext4"]
    assert "step 2 (two) failed" in result.output
    assert "mkfs: device busy" in result.output
    assert "not run: 3" in result.output


def test_executor_ctrl_c_mid_run(tmp_path):
    calls = []

    def runner(argv, timeout=5.0):
        calls.append(argv[0])
        if argv[0] == "mkfs.ext4":
            raise KeyboardInterrupt
        return 0, "", ""

    result = execute(three_step_plan(tmp_path), runner=runner, fs_ops=FsOps())
    assert result.ok is False and result.done == [0] and result.failed == 1
    assert "interrupted" in result.output
    assert calls == ["mdadm", "mkfs.ext4"]


def test_long_steps_get_long_timeout(tmp_path):
    seen = []

    def runner(argv, timeout=5.0):
        seen.append(timeout)
        return 0, "", ""

    execute(three_step_plan(tmp_path), runner=runner, fs_ops=FsOps())
    assert min(seen) >= 3600


def test_uuid_substitution(tmp_path):
    fstab = tmp_path / "fstab"
    fstab.write_text("UUID=aaaa / ext4 defaults 0 1\n")
    plan = Plan(title="t", device="/dev/md0", steps=[
        Step("fstab", edit=(str(fstab), "UUID={UUID} /srv ext4 defaults,nofail 0 2"), skip_if=r"^\S+\s+/srv/?\s"),
    ])
    runner = FakeRunner({"blkid": (0, "1234-abcd\n", "")})
    result = execute(plan, runner=runner, fs_ops=FsOps())
    assert result.ok
    assert runner.calls == [["blkid", "-s", "UUID", "-o", "value", "/dev/md0"]]
    assert fstab.read_text().splitlines()[-1] == "UUID=1234-abcd /srv ext4 defaults,nofail 0 2"


def test_array_line_substitution(tmp_path):
    conf = tmp_path / "mdadm.conf"
    plan = Plan(title="t", device="/dev/md0", steps=[Step("conf", edit=(str(conf), "{ARRAY}"))])
    brief = "ARRAY /dev/md0 metadata=1.2 UUID=3f1c2a9e:5b7d4e21:9a8c6f10:2e4b7d93\n"
    result = execute(plan, runner=FakeRunner({"mdadm": (0, brief, "")}), fs_ops=FsOps())
    assert result.ok
    assert conf.read_text() == brief


def test_placeholder_failure_stops(tmp_path):
    fstab = tmp_path / "fstab"
    fstab.write_text("")
    plan = Plan(title="t", device="/dev/md0", steps=[Step("fstab", edit=(str(fstab), "UUID={UUID} /srv"))])
    result = execute(plan, runner=FakeRunner({"blkid": (2, "", "")}), fs_ops=FsOps())
    assert result.ok is False and result.failed == 0
    assert fstab.read_text() == ""


def test_conf_append_idempotent(tmp_path):
    conf = tmp_path / "mdadm.conf"
    original = "ARRAY /dev/md0 metadata=1.2 UUID=x\nMAILADDR admin@example.org\n"
    conf.write_text(original)
    ops = FsOps()
    assert ops.append_line(str(conf), "ARRAY /dev/md0 metadata=1.2 UUID=x") == "skipped"
    assert ops.append_line(str(conf), "MAILADDR root", skip_if=r"^\s*(MAILADDR|PROGRAM)\s") == "skipped"
    assert conf.read_text() == original
    missing = tmp_path / "new.conf"
    assert ops.append_line(str(missing), "MAILADDR root") == "added"
    assert missing.read_text() == "MAILADDR root\n"


def test_backup_written_before_edit(tmp_path):
    fstab = tmp_path / "fstab"
    fstab.write_text("UUID=aaaa / ext4 defaults 0 1")  # no trailing newline
    ops = FsOps()
    assert ops.append_line(str(fstab), "UUID=b /srv ext4 defaults,nofail 0 2") == "added"
    assert ops.append_line(str(fstab), "UUID=c /srv2 ext4 defaults,nofail 0 2") == "added"
    backup = tmp_path / "fstab.srvctl.bak"
    assert backup.read_text() == "UUID=aaaa / ext4 defaults 0 1"
    assert fstab.read_text() == ("UUID=aaaa / ext4 defaults 0 1\nUUID=b /srv ext4 defaults,nofail 0 2\n"
                                 "UUID=c /srv2 ext4 defaults,nofail 0 2\n")


def test_fstab_same_mountpoint_skipped(tmp_path):
    fstab = tmp_path / "fstab"
    fstab.write_text("/dev/sdz1 /srv/data ext4 defaults 0 2\n")
    result = FsOps().append_line(str(fstab), "UUID=new /srv/data ext4 defaults,nofail 0 2",
                                 skip_if=r"^\S+\s+/srv/data/?\s")
    assert result == "skipped"
    assert not (tmp_path / "fstab.srvctl.bak").exists()


def test_write_step(tmp_path):
    target = tmp_path / "sync_action"
    target.write_text("idle\n")
    plan = Plan(title="t", steps=[Step("scrub", write=(str(target), "check"))])
    assert execute(plan, runner=FakeRunner(), fs_ops=FsOps()).ok
    assert target.read_text() == "check"


def test_write_step_failure_reported(tmp_path):
    plan = Plan(title="t", steps=[Step("scrub", write=(str(tmp_path / "no" / "dir" / "x"), "check"))])
    result = execute(plan, runner=FakeRunner(), fs_ops=FsOps())
    assert result.ok is False and result.failed == 0


def test_require_root(monkeypatch):
    monkeypatch.setattr(os, "geteuid", lambda: 1000)
    with pytest.raises(SystemExit) as err:
        require_root()
    assert "needs root" in str(err.value)
    monkeypatch.setattr(os, "geteuid", lambda: 0)
    require_root()


def test_stop_between_steps(tmp_path):
    runner = FakeRunner()
    lines = []
    result = execute(three_step_plan(tmp_path), runner=runner, echo=lines.append,
                     stop=lambda: len(runner.calls) >= 1)
    assert result.ok is False
    assert result.stopped is True
    assert result.done == [0]
    assert len(runner.calls) == 1
    assert "stopped before step 2" in result.output
    assert "not run: 2, 3" in result.output


def test_show_output_echoes_stdout():
    plan = Plan(title="t", steps=[Step("one", argv=["mdadm", "--detail"])])
    runner = FakeRunner({"mdadm": (0, "line1\nline2\n", "")})
    shown, hidden = [], []
    execute(plan, runner=runner, echo=shown.append, show_output=True)
    execute(plan, runner=runner, echo=hidden.append)
    assert "    line1" in shown and "    line2" in shown
    assert "    line1" not in hidden and "    line2" not in hidden


def test_show_output_caps_lines():
    plan = Plan(title="t", steps=[Step("one", argv=["mkfs.ext4"])])
    out = "\n".join("l%d" % i for i in range(50)) + "\n"
    lines = []
    execute(plan, runner=FakeRunner({"mkfs.ext4": (0, out, "")}), echo=lines.append, show_output=True)
    output = [line for line in lines if line.startswith("    ")]
    assert len(output) <= 20
    assert output[-1] == "    \u2026 31 more lines"


def test_tokens_match():
    from srvctl.executor import tokens_match

    plan = Plan(title="t", confirm_tokens=["sdb", "sdc"])
    assert tokens_match("/dev/sdb, sdc", plan) is True
    assert tokens_match("sdb", plan) is False
    assert tokens_match("sdb sdc sdd", plan) is False


def test_run_cmd_new_session_detaches_from_terminal_signals():
    import os

    from srvctl.util import run_cmd

    rc, out, _ = run_cmd(["sh", "-c", "ps -o sid= -p $$"], new_session=True)
    assert rc == 0
    assert int(out.split()[0]) != os.getsid(0)
    rc, out, _ = run_cmd(["sh", "-c", "ps -o sid= -p $$"])
    assert int(out.split()[0]) == os.getsid(0)


def test_detached_runner_used_by_app_flows():
    import srvctl.actions as actions
    import inspect

    assert inspect.signature(actions.ActionFlow.start).parameters["runner"].default is actions.run_detached
