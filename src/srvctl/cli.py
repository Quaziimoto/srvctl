"""Command-line entry point for srvctl."""

from __future__ import annotations

import argparse
import os
import signal
import sys
import time
from typing import List, Optional

from . import __version__
from .checks import evaluate, exit_code, overall
from .collectors.blockdev import Eligibility, list_disks, normalize_device
from .collectors.kernel import load_kconfig, missing_options
from .config import AppConfig, load_config, write_default_config
from .executor import confirm, execute, missing_tools, missing_tools_message, render_plan, require_root
from .history import HISTORY_PATH, append_sample, load_samples, sample_from_snapshot
from .raidplan import (
    FILESYSTEMS,
    MIN_DISKS,
    PlanError,
    md_members,
    next_md_name,
    plan_add,
    plan_create,
    plan_remove,
    plan_replace,
    plan_scrub,
    scrub_cron_line,
    suggest_level,
)
from .renderers import (
    check_text,
    cpu_text,
    disk_text,
    disks_table,
    errors_text,
    memory_text,
    network_text,
    raid_list_text,
    render_alerts_json,
    render_json,
    services_text,
    status_text,
    updates_text,
)
from .snapshot import Snapshotter, is_root
from .util import run_cmd

FORMATS = ("table", "json")
DEFAULT_COMMAND = "status"
SECTIONS = {
    "cpu": (cpu_text, "CPU utilisation and top CPU processes"),
    "memory": (memory_text, "memory, swap and top memory processes"),
    "disk": (disk_text, "filesystem, inode and disk I/O details"),
    "network": (network_text, "interface throughput and TCP socket counts"),
    "services": (services_text, "OpenRC service states"),
    "gentoo": (updates_text, "sync age, pending updates, GLSAs, ._cfg files, kernel"),
}

# Seams replaced in tests.
runner = run_cmd
input_fn = input


def stdin_is_tty() -> bool:
    return sys.stdin.isatty()


def interactive_tty() -> bool:
    return sys.stdin.isatty() and sys.stdout.isatty()


def collect_snapshot(cfg: AppConfig, slow: bool):
    snapshotter = Snapshotter(cfg)
    if slow:
        return snapshotter.collect(prime=True)
    snapshotter.fast()
    time.sleep(0.25)
    return snapshotter.fast()


def _common_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(add_help=False)
    parser.add_argument("--config", metavar="PATH", default=argparse.SUPPRESS,
                        help="config file (default: ~/.config/srvctl/config.ini or /etc/srvctl.conf)")
    parser.add_argument("--format", choices=FORMATS, default=argparse.SUPPRESS,
                        help="output format for non-interactive commands (default: table)")
    return parser


def build_parser() -> argparse.ArgumentParser:
    common = _common_parser()
    parser = argparse.ArgumentParser(
        prog="srvctl",
        description="Server management for Gentoo: mdadm RAID, health checks, disk errors, live dashboard.",
        parents=[common],
    )
    parser.add_argument("--version", action="version", version="srvctl " + __version__)
    sub = parser.add_subparsers(dest="command", metavar="COMMAND")

    app = sub.add_parser("app", parents=[common], help="the full-screen app (default on a terminal)")
    app.add_argument("--refresh", type=float, metavar="SECONDS", help="fast refresh interval")
    app.add_argument("--no-color", action="store_true", help="disable colours")
    sub.add_parser("status", parents=[common], help="one-screen health summary (default when not on a terminal)")
    check = sub.add_parser("check", parents=[common], help="run all checks; exit 0 ok, 1 warning, 2 critical")
    check.add_argument("-q", "--quiet", action="store_true", help="print nothing when everything is OK")
    sub.add_parser("errors", parents=[common], help="disk and I/O errors grouped by device")

    watch = sub.add_parser("watch", parents=[common], help="the full-screen app, opened on the Overview tab")
    watch.add_argument("--refresh", type=float, metavar="SECONDS", help="fast refresh interval")
    watch.add_argument("--no-color", action="store_true", help="disable colours")

    raid = sub.add_parser("raid", parents=[common], help="manage mdadm RAID arrays")
    rsub = raid.add_subparsers(dest="raid_command", metavar="ACTION")
    rsub.required = True
    rsub.add_parser("list", parents=[common], help="list arrays")
    detail = rsub.add_parser("detail", parents=[common], help="show one array in detail")
    detail.add_argument("array")
    rsub.add_parser("disks", parents=[common], help="list disks and whether they can join an array")
    create = rsub.add_parser("create", parents=[common], help="create a new array (asks for anything not given)")
    create.add_argument("disks", nargs="*", metavar="DISK", help="disks to use, e.g. sdb sdc")
    create.add_argument("--level", choices=sorted(MIN_DISKS), help="RAID level")
    create.add_argument("--fs", choices=FILESYSTEMS, help="make a filesystem on the array")
    create.add_argument("--mount", metavar="PATH", help="mount point (adds an fstab entry)")
    create.add_argument("--name", metavar="mdN", help="array name (default: next free mdN)")
    for name, text, args in (
        ("add-disk", "add a disk (rebuild target or hot spare)", ("array", "disk")),
        ("remove-disk", "fail and remove a member", ("array", "disk")),
        ("replace", "replace a member with a new disk", ("array", "old", "new")),
        ("scrub", "check every block of an array", ("array",)),
    ):
        p = rsub.add_parser(name, parents=[common], help=text)
        for arg in args:
            p.add_argument(arg)
        if name == "scrub":
            p.add_argument("--schedule", action="store_true", help="print a monthly cron line instead")
    for p in rsub.choices.values():
        if p.prog.split()[-1] in ("create", "add-disk", "remove-disk", "replace", "scrub"):
            p.add_argument("--dry-run", action="store_true", help="show the plan and change nothing")

    for name, (_fn, text) in SECTIONS.items():
        sub.add_parser(name, parents=[common], help=text)
    snapshot = sub.add_parser("snapshot", parents=[common], help="write a JSON snapshot")
    snapshot.add_argument("-o", "--output", metavar="PATH", help="write JSON to PATH instead of stdout")

    init = sub.add_parser("init-config", help="write a commented default config file")
    init.add_argument("path", nargs="?", help="default: /etc/srvctl.conf as root, else ~/.config/srvctl/config.ini")
    init.add_argument("--force", action="store_true", help="overwrite an existing file")
    return parser


def _emit(text: str) -> None:
    sys.stdout.write(text.rstrip("\n") + "\n")
    sys.stdout.flush()


def _ask(prompt: str, default: str = "") -> str:
    try:
        answer = input_fn(prompt).strip()
    except (KeyboardInterrupt, EOFError):
        raise SystemExit("\ncancelled; nothing was changed")
    return answer or default


# ------------------------------------------------------------------ raid
def _pick(eligibility: List[Eligibility], name: str) -> Eligibility:
    wanted = normalize_device(name)
    for e in eligibility:
        if e.disk.name == wanted:
            return e
    raise PlanError("no disk named %s (see: srvctl raid disks)" % name)


def _find_array(arrays, name: str):
    name = os.path.basename(name)
    for a in arrays:
        if a.name == name:
            return a
    raise PlanError("no array %s (see: srvctl raid list)" % name)


def _kernel_ok(level: str) -> bool:
    kconfig = load_kconfig()
    if kconfig is None:
        _emit("note: kernel config not found (/proc/config.gz, /boot/config-*, /usr/src/linux/.config); "
              "assuming md %s support is present" % level)
        return True
    missing = missing_options(level, kconfig)
    if missing:
        _emit("Your kernel is missing RAID support needed for %s. Enable these options "
              "(Device Drivers -> Multiple devices driver support), rebuild and reboot:" % level)
        _emit("\n".join("  " + opt for opt in missing))
        return False
    return True


def _create_plan(args, arrays):
    members = md_members(arrays)
    eligibility = list_disks(runner=runner, md_members=members)
    disks = list(args.disks)
    interactive = not disks
    if interactive:
        if not stdin_is_tty():
            raise PlanError("no terminal to ask on: name the disks, e.g. srvctl raid create --level raid1 sdb sdc")
        _emit(disks_table(eligibility))
        usable = [e.disk.name for e in eligibility if e.ok]
        if not usable:
            raise PlanError("no usable disks: a disk must be blank, unmounted and not partitioned")
        disks = _ask("Disks to use [%s]: " % " ".join(usable), " ".join(usable)).replace(",", " ").split()
    chosen = [_pick(eligibility, name) for name in disks]
    level = args.level
    if not level:
        default = suggest_level(len(chosen))
        level = _ask("RAID level (%s) [%s]: " % (", ".join(sorted(MIN_DISKS)), default), default) \
            if interactive else default
    fs, mount = args.fs, args.mount
    if interactive and fs is None:
        answer = _ask("Filesystem (ext4, xfs, none) [ext4]: ", "ext4")
        fs = None if answer == "none" else answer
    if interactive and fs and mount is None:
        mount = _ask("Mount point (blank for none): ", "") or None
    if not _kernel_ok(level):
        return None
    name = args.name or next_md_name([a.name for a in arrays])
    return plan_create(level, chosen, fs, mount, name)


def _raid_plan(args, arrays):
    action = args.raid_command
    if action == "create":
        return _create_plan(args, arrays)
    array = _find_array(arrays, args.array)
    if action == "scrub":
        return plan_scrub(array)
    if action == "remove-disk":
        return plan_remove(array, normalize_device(args.disk))
    eligibility = list_disks(runner=runner, md_members=md_members(arrays))
    if action == "add-disk":
        return plan_add(array, _pick(eligibility, args.disk))
    return plan_replace(array, normalize_device(args.old), _pick(eligibility, args.new))


def _run_raid(args, cfg) -> int:
    action = args.raid_command
    snapshot = collect_snapshot(cfg, slow=False)
    arrays = snapshot.raid
    if action == "list":
        _emit(raid_list_text(arrays))
        return 0
    if action == "disks":
        _emit(disks_table(list_disks(runner=runner, md_members=md_members(arrays))))
        return 0
    try:
        if action == "detail":
            array = _find_array(arrays, args.array)
            _emit(raid_list_text([array]))
            if is_root():
                _, out, err = runner(["mdadm", "--detail", "/dev/" + array.name], timeout=30)
                _emit("\n" + (out or err))
            else:
                _emit("\n(run as root for full mdadm --detail output)")
            return 0
        if action == "scrub" and args.schedule:
            array = _find_array(arrays, args.array)
            _emit("Add this line to /etc/cron.d/srvctl-scrub to check %s at 03:00 on the 1st of each month:"
                  % array.name)
            _emit(scrub_cron_line(array.name))
            return 0
        plan = _raid_plan(args, arrays)
    except PlanError as exc:
        _emit("srvctl: %s" % exc)
        return 2
    if plan is None:
        return 3
    _emit(render_plan(plan))
    missing = missing_tools(plan)
    if missing:
        _emit("\nsrvctl: " + missing_tools_message(missing))
        return 2
    if args.dry_run:
        _emit("\n(dry run: nothing was changed)")
        return 0
    require_root(is_root)
    _emit("")
    if not confirm(plan, input_fn=input_fn):
        _emit("Cancelled; nothing was changed.")
        return 1
    result = execute(plan, runner=runner, echo=_emit)
    if not result.ok:
        return 2
    _emit("Done. Follow progress with: srvctl status   (or srvctl watch)")
    return 0


# ------------------------------------------------------------------ main
def _record(snapshot) -> List[dict]:
    samples = load_samples(HISTORY_PATH)
    sample = sample_from_snapshot(snapshot)
    now = time.time()
    append_sample(HISTORY_PATH, sample, now=now)
    return samples + [dict(sample, t=now)]


def main(argv: Optional[List[str]] = None) -> int:
    try:  # behave like a normal filter when piped into head/less
        signal.signal(signal.SIGPIPE, signal.SIG_DFL)
    except (AttributeError, ValueError):
        pass
    args = build_parser().parse_args(argv)
    command = args.command or ("app" if interactive_tty() else DEFAULT_COMMAND)

    if command == "init-config":
        default = "/etc/srvctl.conf" if is_root() else "~/.config/srvctl/config.ini"
        path = os.path.abspath(os.path.expanduser(args.path or default))
        if os.path.exists(path) and not args.force:
            sys.stderr.write("srvctl: %s already exists (use --force to overwrite)\n" % path)
            return 3
        try:
            write_default_config(path)
        except OSError as exc:
            sys.stderr.write("srvctl: cannot write %s: %s\n" % (path, exc))
            return 3
        _emit("wrote %s" % path)
        return 0

    cfg = load_config(getattr(args, "config", None))
    fmt = getattr(args, "format", "table")

    if command in ("app", "watch"):
        if not interactive_tty():
            sys.stderr.write("srvctl: the app needs an interactive terminal; use 'srvctl status'\n")
            return 3
        from . import app as app_module

        try:
            app_module.run_app(cfg, refresh=getattr(args, "refresh", None),
                               color=not getattr(args, "no_color", False), tab="overview")
        except KeyboardInterrupt:
            return 130
        return 0

    if command == "raid":
        return _run_raid(args, cfg)

    slow = command in ("status", "check", "errors", "services", "gentoo", "snapshot")
    try:
        snapshot = collect_snapshot(cfg, slow=slow)
        samples = _record(snapshot) if command in ("status", "check") else load_samples(HISTORY_PATH)
        alerts = evaluate(snapshot, cfg, samples)
    except Exception as exc:  # keep failures reportable, not traceback-laden
        sys.stderr.write("srvctl: collection failed: %s\n" % exc)
        return 3

    if command == "check":
        if fmt == "json":
            _emit(render_alerts_json(alerts))
        elif not (args.quiet and overall(alerts) == "OK"):
            _emit(check_text(alerts))
        return exit_code(alerts)
    if command == "status":
        _emit(render_json(snapshot, alerts) if fmt == "json" else status_text(snapshot, cfg, alerts))
        return 0
    if command == "errors":
        _emit(render_json(snapshot, alerts) if fmt == "json" else errors_text(snapshot))
        return 0
    if command == "snapshot":
        payload = render_json(snapshot, alerts)
        if args.output:
            try:
                with open(args.output, "w", encoding="utf-8") as handle:
                    handle.write(payload + "\n")
            except OSError as exc:
                sys.stderr.write("srvctl: cannot write %s: %s\n" % (args.output, exc))
                return 3
        else:
            _emit(payload)
        return 0
    _emit(render_json(snapshot, alerts) if fmt == "json" else SECTIONS[command][0](snapshot))
    return 0
