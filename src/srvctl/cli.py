"""Command-line entry point for srvctl."""

from __future__ import annotations

import argparse
import os
import signal
import sys

from . import __version__
from .checks import evaluate, overall
from .config import load_config, write_default_config
from .renderers import (
    check_text,
    cpu_text,
    disk_text,
    logs_text,
    memory_text,
    network_text,
    render_alerts_json,
    render_json,
    security_text,
    services_text,
    status_text,
    updates_text,
)
from .snapshot import Snapshotter

FORMATS = ("table", "json")


def _common_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(add_help=False)
    parser.add_argument(
        "--config",
        metavar="PATH",
        default=argparse.SUPPRESS,
        help="config file (default: ~/.config/srvctl/config.ini or /etc/srvctl.conf)",
    )
    parser.add_argument(
        "--format",
        choices=FORMATS,
        default=argparse.SUPPRESS,
        help="output format for non-interactive commands (default: table)",
    )
    return parser


def build_parser() -> argparse.ArgumentParser:
    common = _common_parser()
    parser = argparse.ArgumentParser(
        prog="srvctl",
        description="btop-style terminal monitor for RHEL servers.",
        parents=[common],
    )
    parser.add_argument("--version", action="version", version="srvctl " + __version__)
    sub = parser.add_subparsers(dest="command", metavar="COMMAND")

    tui = sub.add_parser("tui", parents=[common], help="open the full-screen dashboard (default)")
    tui.add_argument("--refresh", type=float, metavar="SECONDS", help="fast refresh interval")
    tui.add_argument("--no-color", action="store_true", help="disable colours")

    sub.add_parser("status", parents=[common], help="one-shot health summary")
    sub.add_parser("check", parents=[common], help="threshold checks with Nagios-style exit codes")

    for name, text in (
        ("cpu", "CPU utilisation and top CPU processes"),
        ("memory", "memory, swap and top memory processes"),
        ("disk", "filesystem, inode and disk I/O details"),
        ("network", "interface throughput and TCP socket counts"),
        ("services", "systemd failed units and watched services"),
        ("logs", "recent journal errors and access failures"),
        ("updates", "pending dnf updates and reboot state"),
        ("security", "SELinux, firewall and access posture"),
    ):
        sub.add_parser(name, parents=[common], help=text)

    snapshot = sub.add_parser("snapshot", parents=[common], help="write a JSON snapshot")
    snapshot.add_argument("-o", "--output", metavar="PATH", help="write JSON to PATH instead of stdout")

    init = sub.add_parser("init-config", help="write a commented default config file")
    init.add_argument("path", nargs="?", default=os.path.expanduser("~/.config/srvctl/config.ini"))
    init.add_argument("--force", action="store_true", help="overwrite an existing file")
    return parser


def _emit(text: str) -> None:
    sys.stdout.write(text.rstrip("\n") + "\n")


def _snapshot(cfg, slow: bool):
    snapshotter = Snapshotter(cfg)
    if slow:
        return snapshotter.collect(prime=True)
    snapshotter.fast()
    import time

    time.sleep(0.25)
    return snapshotter.fast()


def _section_text(name: str, snapshot) -> str:
    if name == "cpu":
        return cpu_text(snapshot)
    if name == "memory":
        return memory_text(snapshot)
    if name == "disk":
        return disk_text(snapshot)
    if name == "network":
        return network_text(snapshot)
    if name == "services":
        return services_text(snapshot)
    if name == "logs":
        return logs_text(snapshot)
    if name == "updates":
        return updates_text(snapshot)
    if name == "security":
        return security_text(snapshot)
    raise ValueError(name)


def main(argv=None) -> int:
    # Behave like a normal CLI filter when piped into head/less.
    try:
        signal.signal(signal.SIGPIPE, signal.SIG_DFL)
    except (AttributeError, ValueError):
        pass
    parser = build_parser()
    args = parser.parse_args(argv)
    command = args.command or "tui"

    if command == "init-config":
        path = os.path.abspath(os.path.expanduser(args.path))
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

    if command == "tui":
        if not (sys.stdin.isatty() and sys.stdout.isatty()):
            sys.stderr.write(
                "srvctl: the dashboard needs an interactive terminal; "
                "use 'srvctl status' or 'srvctl check'\n"
            )
            return 3
        from .tui import run_dashboard

        try:
            run_dashboard(cfg, refresh=getattr(args, "refresh", None), color=not getattr(args, "no_color", False))
        except KeyboardInterrupt:
            return 130
        return 0

    slow = command in ("status", "check", "services", "logs", "updates", "security", "snapshot")
    try:
        snapshot = _snapshot(cfg, slow=slow)
        alerts = evaluate(snapshot, cfg)
    except Exception as exc:  # keep failures reportable, not traceback-laden
        sys.stderr.write("srvctl: collection failed: %s\n" % exc)
        return 3

    if command == "snapshot":
        payload = render_json(snapshot, alerts)
        if getattr(args, "output", None):
            try:
                with open(args.output, "w", encoding="utf-8") as handle:
                    handle.write(payload + "\n")
            except OSError as exc:
                sys.stderr.write("srvctl: cannot write %s: %s\n" % (args.output, exc))
                return 3
        else:
            _emit(payload)
        return 0

    if command == "check":
        if fmt == "json":
            _emit(render_alerts_json(alerts))
        else:
            _emit(check_text(alerts))
        return {"OK": 0, "WARN": 1, "CRIT": 2}[overall(alerts)]

    if command == "status":
        if fmt == "json":
            _emit(render_json(snapshot, alerts))
        else:
            _emit(status_text(snapshot, cfg, alerts))
        return 0

    if fmt == "json":
        _emit(render_json(snapshot, alerts))
    else:
        _emit(_section_text(command, snapshot))
    return 0
