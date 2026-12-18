import json

import pytest

import srvctl.cli as cli
import srvctl.raidplan as raidplan
from srvctl.cli import build_parser, main
from srvctl.collectors.blockdev import Disk, Eligibility
from srvctl.model import (
    DiskError,
    KlogReport,
    MountUsage,
    PortageReport,
    RaidArray,
    SlowReport,
    SmartReport,
    Snapshot,
    SystemInfo,
)

TB = 1000204886016


def make_snap(raid=None, smart=None, errors=None):
    s = Snapshot(system=SystemInfo(hostname="gentoo", os_name="Gentoo Linux", cpu_count=4))
    s.mem.total, s.mem.used = 1000, 100
    s.mounts = [MountUsage(mount="/", total=100 << 30, used=10 << 30, pct=10.0)]
    s.raid = raid or []
    s.slow = SlowReport(
        portage=PortageReport(sync_age_days=1.0, glsa=[]),
        smart=smart if smart is not None else [SmartReport(device="sdb", note="needs root")],
        klog=KlogReport(available=True, source="dmesg", errors=errors or []),
    )
    return s


DISKS = [
    Eligibility(Disk(name="sda", path="/dev/sda", size=2 * TB, model="WDC 2TB"), False, "system disk (holds /)"),
    Eligibility(Disk(name="sdb", path="/dev/sdb", size=TB, model="ST1000"), True, ""),
    Eligibility(Disk(name="sdc", path="/dev/sdc", size=TB, model="ST1000"), True, ""),
]


class Recorder:
    def __init__(self):
        self.calls = []

    def __call__(self, argv, timeout=5.0):
        self.calls.append(list(argv))
        if argv[0] == "blkid":
            return 0, "uuid-1\n", ""
        if argv[:3] == ["mdadm", "--detail", "--brief"]:
            return 0, "ARRAY /dev/md0 metadata=1.2 UUID=x\n", ""
        return 0, "", ""


@pytest.fixture
def env(monkeypatch, tmp_path):
    state = {"snap": make_snap(), "root": False, "runner": Recorder(), "kconfig": {
        "CONFIG_MD": "y", "CONFIG_BLK_DEV_MD": "y", "CONFIG_MD_RAID1": "y", "CONFIG_MD_RAID456": "y",
        "CONFIG_MD_RAID10": "y", "CONFIG_MD_RAID0": "y"}, "answers": []}
    monkeypatch.setattr(cli, "collect_snapshot", lambda cfg, slow: state["snap"])
    monkeypatch.setattr(cli, "is_root", lambda: state["root"])
    monkeypatch.setattr(cli, "runner", lambda argv, timeout=5.0: state["runner"](argv, timeout))
    monkeypatch.setattr(cli, "list_disks", lambda runner=None, md_members=None: DISKS)
    monkeypatch.setattr(cli, "load_kconfig", lambda: state["kconfig"])
    monkeypatch.setattr(cli, "input_fn", lambda prompt: state["answers"].pop(0))
    monkeypatch.setattr(cli, "stdin_is_tty", lambda: True)
    monkeypatch.setattr(cli, "HISTORY_PATH", str(tmp_path / "history.jsonl"))
    monkeypatch.setattr(raidplan, "MDADM_CONF", str(tmp_path / "mdadm.conf"))
    monkeypatch.setattr(raidplan, "FSTAB", str(tmp_path / "fstab"))
    monkeypatch.setattr(cli, "load_config", lambda path=None: cli.AppConfig())
    return state


def test_default_command_is_status():
    assert build_parser().parse_args([]).command is None
    assert cli.DEFAULT_COMMAND == "status"


def test_options_before_subcommand_are_kept():
    args = build_parser().parse_args(["--config", "/etc/srvctl.conf", "check"])
    assert (args.command, args.config) == ("check", "/etc/srvctl.conf")


def test_check_exit_codes(env, capsys):
    assert main(["check"]) == 0
    env["snap"] = make_snap(raid=[RaidArray(name="md0", level="raid1", degraded=True, bitmap="U_")])
    assert main(["check"]) == 2
    assert "md0" in capsys.readouterr().out
    env["snap"] = make_snap(smart=[SmartReport(device="sdb", available=True, passed=True, temp_c=55)])
    assert main(["check"]) == 1


def test_check_quiet_prints_nothing_when_ok(env, capsys):
    assert main(["check", "--quiet"]) == 0
    assert capsys.readouterr().out == ""


def test_check_records_history(env, tmp_path):
    main(["check"])
    lines = (tmp_path / "history.jsonl").read_text().splitlines()
    assert json.loads(lines[0])["fs"] == {"/": 10 << 30}


def test_status_without_root(env, capsys):
    assert main([]) == 0
    out = capsys.readouterr().out
    assert "needs root" in out
    assert "RAID     no md arrays" in out


def test_status_shows_arrays_and_rebuild(env, capsys):
    env["snap"] = make_snap(raid=[RaidArray(name="md0", level="raid1", state="active", bitmap="U_", degraded=True,
                                            members=["sdb"], failed=["sdc"], sync_action="recover",
                                            progress=42.3, eta="12.5min", size=TB)])
    main(["status"])
    out = capsys.readouterr().out
    assert "md0 raid1 active [U_] DEGRADED" in out
    assert "recover 42.3% eta 12.5min" in out


def test_errors_grouped_output(env, capsys):
    env["snap"] = make_snap(errors=[DiskError("sdc", "2026-12-18T09:10:11", "I/O error, dev sdc"),
                                    DiskError("sdc", "2026-12-18T09:10:12", "[sdc] FAILED"),
                                    DiskError("sdb", "2026-12-18T09:12:00", "Buffer I/O error on dev sdb1")],
                            smart=[SmartReport(device="sdc", available=True, passed=True, error_log_count=14)])
    assert main(["errors"]) == 0
    out = capsys.readouterr().out
    assert out.index("sdc (2 kernel errors, 14 in SMART error log)") < out.index("sdb (1 kernel error)")
    assert "2026-12-18T09:10:11  I/O error, dev sdc" in out


def test_raid_list(env, capsys):
    env["snap"] = make_snap(raid=[RaidArray(name="md0", level="raid1", state="active", bitmap="UU",
                                            members=["sdb", "sdc"], size=TB)])
    assert main(["raid", "list"]) == 0
    assert "md0" in capsys.readouterr().out


def test_raid_create_dry_run(env, capsys):
    assert main(["raid", "create", "--dry-run", "--level", "raid1", "--fs", "ext4", "--mount", "/srv/data",
                 "sdb", "/dev/sdc"]) == 0
    out = capsys.readouterr().out
    assert "mdadm --create /dev/md0 --run --metadata=1.2 --level=1 --raid-devices=2" in out
    assert "dry run: nothing was changed" in out
    assert env["runner"].calls == []


def test_raid_create_requires_root(env, capsys):
    with pytest.raises(SystemExit) as err:
        main(["raid", "create", "--level", "raid1", "sdb", "sdc"])
    assert "needs root" in str(err.value)
    assert env["runner"].calls == []


def test_raid_create_kernel_missing(env, capsys):
    env["kconfig"] = {"CONFIG_MD": "y", "CONFIG_BLK_DEV_MD": "y"}
    assert main(["raid", "create", "--dry-run", "--level", "raid1", "sdb", "sdc"]) == 3
    out = capsys.readouterr().out
    assert "CONFIG_MD_RAID1" in out


def test_raid_create_refuses_boot_disk(env, capsys):
    assert main(["raid", "create", "--dry-run", "--level", "raid1", "sda", "sdb"]) == 2
    assert "system disk (holds /)" in capsys.readouterr().out


def test_raid_create_runs_after_typed_confirmation(env, capsys, tmp_path):
    env["root"] = True
    env["answers"] = ["sdb sdc"]
    assert main(["raid", "create", "--level", "raid1", "sdb", "sdc"]) == 0
    assert env["runner"].calls[0][:3] == ["mdadm", "--create", "/dev/md0"]
    assert env["runner"].calls[-1] == ["rc-service", "mdadm", "start"]
    assert (tmp_path / "mdadm.conf").read_text() == "ARRAY /dev/md0 metadata=1.2 UUID=x\nMAILADDR root\n"


def test_raid_create_wrong_confirmation_runs_nothing(env, capsys):
    env["root"] = True
    env["answers"] = ["yes"]
    assert main(["raid", "create", "--level", "raid1", "sdb", "sdc"]) == 1
    assert env["runner"].calls == []
    assert "nothing was changed" in capsys.readouterr().out


def test_raid_create_interactive(env, capsys):
    env["answers"] = ["sdb sdc", "", "ext4", "/srv/data"]
    assert main(["raid", "create", "--dry-run"]) == 0
    out = capsys.readouterr().out
    assert "sda" in out and "system disk (holds /)" in out  # shown, but refused
    assert "--level=1" in out  # suggested level accepted with Enter
    assert "/srv/data" in out


def test_raid_create_non_tty_needs_disks(env, monkeypatch, capsys):
    monkeypatch.setattr(cli, "stdin_is_tty", lambda: False)
    assert main(["raid", "create", "--dry-run"]) == 2
    assert "name the disks" in capsys.readouterr().out


def test_scrub_schedule_prints_cron(env, capsys):
    env["snap"] = make_snap(raid=[RaidArray(name="md0", level="raid1", members=["sdb", "sdc"], bitmap="UU")])
    assert main(["raid", "scrub", "md0", "--schedule"]) == 0
    assert "0 3 1 * * root echo check > /sys/block/md0/md/sync_action" in capsys.readouterr().out


def test_raid_unknown_array(env, capsys):
    assert main(["raid", "scrub", "md9", "--dry-run"]) == 2
    assert "no array md9" in capsys.readouterr().out


def test_no_command_non_tty_runs_status(env, capsys, monkeypatch):
    monkeypatch.setattr(cli, "interactive_tty", lambda: False)
    assert main([]) == 0
    assert "gentoo" in capsys.readouterr().out


def test_no_command_tty_opens_app(env, monkeypatch):
    import srvctl.app as app_mod

    calls = []
    monkeypatch.setattr(cli, "interactive_tty", lambda: True)
    monkeypatch.setattr(app_mod, "run_app", lambda cfg, refresh=None, color=True, tab="overview": calls.append(tab))
    assert main([]) == 0
    assert calls == ["overview"]
    assert main(["watch"]) == 0
    assert main(["app"]) == 0
    assert calls == ["overview"] * 3
