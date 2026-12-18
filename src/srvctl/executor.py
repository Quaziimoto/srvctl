"""Show a plan, get typed confirmation, run it step by step, edit config files safely."""

from __future__ import annotations

import os
import re
import shutil
from dataclasses import dataclass, field
from typing import Callable, List, Optional, Set

from .raidplan import Plan, Step
from .util import run_cmd

STEP_TIMEOUT = 6 * 3600.0  # mkfs on a large array can take a while
# Searched as well as PATH: a non-root user's PATH (e.g. for --dry-run) often lacks the sbin dirs.
SBIN_DIRS = "/usr/local/sbin:/usr/sbin:/sbin"
# Gentoo package that provides each command a plan may run.
PACKAGES = {
    "mdadm": "sys-fs/mdadm",
    "mkfs.ext4": "sys-fs/e2fsprogs",
    "mkfs.xfs": "sys-fs/xfsprogs",
    "blkid": "sys-apps/util-linux",
    "mount": "sys-apps/util-linux",
    "mkdir": "sys-apps/coreutils",
    "rc-update": "sys-apps/openrc",
    "rc-service": "sys-apps/openrc",
}
OUTPUT_LINES = 20  # most lines of a step's stdout shown with show_output


@dataclass
class ExecResult:
    ok: bool
    done: List[int] = field(default_factory=list)
    failed: Optional[int] = None
    stopped: bool = False
    output: str = ""


class FsOps:
    """File edits used by plans. Backs a file up once per run before its first change."""

    def __init__(self) -> None:
        self._backed_up: Set[str] = set()

    def _backup(self, path: str) -> None:
        if path in self._backed_up:
            return
        if os.path.exists(path):
            shutil.copy2(path, path + ".srvctl.bak")
        self._backed_up.add(path)

    def append_line(self, path: str, line: str, skip_if: Optional[str] = None) -> str:
        try:
            with open(path) as fh:
                existing = fh.read()
        except FileNotFoundError:
            existing = ""
        lines = existing.splitlines()
        if line in lines or (skip_if and any(re.search(skip_if, item) for item in lines)):
            return "skipped"
        self._backup(path)
        prefix = "" if existing == "" or existing.endswith("\n") else "\n"
        with open(path, "a") as fh:
            fh.write(prefix + line + "\n")
        return "added"

    def write_file(self, path: str, content: str) -> None:
        with open(path, "w") as fh:
            fh.write(content)


def _describe(step: Step) -> str:
    if step.argv:
        return "$ " + " ".join(step.argv)
    if step.edit:
        return "append to %s: %s" % step.edit
    if step.write:
        return "write '%s' to %s" % (step.write[1], step.write[0])
    return ""


def render_plan(plan: Plan) -> str:
    out = [plan.title, ""]
    for index, step in enumerate(plan.steps, 1):
        out.append("  %d. %s" % (index, step.description))
        out.append("     " + _describe(step))
    if plan.warnings:
        out.append("")
        out.extend("  ! " + w for w in plan.warnings)
    return "\n".join(out)


def find_tool(cmd: str) -> bool:
    return bool(shutil.which(cmd) or shutil.which(cmd, path=SBIN_DIRS))


def missing_tools(plan: Plan) -> List[str]:
    """Commands the plan runs that are not installed, in plan order. Includes the lookups
    the executor makes for {UUID} (blkid) and {ARRAY} (mdadm)."""
    needed: List[str] = []
    for step in plan.steps:
        if step.argv:
            needed.append(step.argv[0])
        if step.edit and "{UUID}" in step.edit[1]:
            needed.append("blkid")
        if step.edit and "{ARRAY}" in step.edit[1]:
            needed.append("mdadm")
    missing: List[str] = []
    for cmd in needed:
        if cmd not in missing and not find_tool(cmd):
            missing.append(cmd)
    return missing


def missing_tools_message(missing: List[str]) -> str:
    names = ", ".join(missing)
    packages = sorted({PACKAGES[cmd] for cmd in missing if cmd in PACKAGES})
    text = "not installed: %s; nothing was changed" % names
    if packages:
        text += " (install with: emerge --ask %s)" % " ".join(packages)
    return text


def _tokens(text: str) -> Set[str]:
    return {os.path.basename(t) for t in re.split(r"[\s,]+", text.strip()) if t}


def tokens_match(answer: str, plan: Plan) -> bool:
    """True when the typed answer names exactly the plan's confirm tokens (any order, /dev/ and commas allowed)."""
    return _tokens(answer) == set(plan.confirm_tokens)


def confirm(plan: Plan, input_fn=input) -> bool:
    prompt = "Type %s to continue: " % " ".join(plan.confirm_tokens)
    try:
        answer = input_fn(prompt)
    except (KeyboardInterrupt, EOFError):
        return False
    return tokens_match(answer, plan)


def _resolve(line: str, plan: Plan, runner) -> Optional[str]:
    if "{UUID}" in line:
        rc, out, _ = runner(["blkid", "-s", "UUID", "-o", "value", plan.device], timeout=30)
        uuid = out.strip()
        if rc != 0 or not uuid:
            return None
        line = line.replace("{UUID}", uuid)
    if "{ARRAY}" in line:
        rc, out, _ = runner(["mdadm", "--detail", "--brief", plan.device], timeout=30)
        array = next((item for item in out.splitlines() if item.startswith("ARRAY")), "")
        if rc != 0 or not array:
            return None
        line = line.replace("{ARRAY}", array)
    return line


def _run_step(step: Step, plan: Plan, runner, fs_ops: FsOps, output: Optional[List[str]] = None) -> Optional[str]:
    """Run one step; return None on success or an error message. A command's stdout goes into ``output``."""
    if step.argv:
        rc, out, err = runner(step.argv, timeout=STEP_TIMEOUT)
        if rc != 0:
            detail = (err.strip() or out.strip() or "no output").splitlines()[-3:]
            return "exit %d: %s" % (rc, " | ".join(detail))
        if output is not None:
            output.extend(out.splitlines())
        return None
    if step.edit:
        path, line = step.edit
        resolved = _resolve(line, plan, runner)
        if resolved is None:
            return "could not look up the new array's details for %s" % path
        try:
            fs_ops.append_line(path, resolved, step.skip_if)
        except OSError as exc:
            return str(exc)
        return None
    if step.write:
        try:
            fs_ops.write_file(*step.write)
        except OSError as exc:
            return str(exc)
    return None


def _output_lines(lines: List[str]) -> List[str]:
    lines = [line for line in lines if line.strip()]
    if len(lines) <= OUTPUT_LINES:
        return ["    " + line for line in lines]
    keep = OUTPUT_LINES - 1
    return ["    " + line for line in lines[:keep]] + ["    \u2026 %d more lines" % (len(lines) - keep)]


def execute(plan: Plan, runner=run_cmd, fs_ops: Optional[FsOps] = None, echo=None,
            stop: Optional[Callable[[], bool]] = None, show_output: bool = False) -> ExecResult:
    """Run the plan's steps in order. ``stop`` is asked before every step after the first;
    when it returns True nothing more runs. ``show_output`` echoes each command's stdout."""
    fs_ops = fs_ops or FsOps()
    result = ExecResult(ok=True)
    lines: List[str] = []
    total = len(plan.steps)
    missing = missing_tools(plan)
    if missing:
        # Refuse before step 1: a half-run plan (array made, no filesystem) is worse than none.
        result.ok = False
        result.output = missing_tools_message(missing)
        if echo:
            echo(result.output)
        return result

    def say(text: str) -> None:
        lines.append(text)
        if echo:
            echo(text)

    def report_rest(index: int) -> None:
        remaining = list(range(index + 1, total + 1))
        if remaining:
            say("not run: " + ", ".join(str(n) for n in remaining))
        if result.done:
            say("completed: " + ", ".join(str(n + 1) for n in result.done))

    for index, step in enumerate(plan.steps):
        if index and stop and stop():
            result.ok = False
            result.stopped = True
            say("stopped before step %d" % (index + 1))
            report_rest(index)
            break
        say("[%d/%d] %s" % (index + 1, total, step.description))
        output: List[str] = []
        try:
            error = _run_step(step, plan, runner, fs_ops, output)
        except KeyboardInterrupt:
            error = "interrupted"
        if error:
            result.ok = False
            result.failed = index
            say("step %d (%s) failed: %s" % (index + 1, step.description, error))
            report_rest(index + 1)
            break
        if show_output:
            for line in _output_lines(output):
                say(line)
        result.done.append(index)
    result.output = "\n".join(lines)
    return result


def require_root(check=None) -> None:
    if not (check() if check else os.geteuid() == 0):
        raise SystemExit("this command needs root (try: sudo srvctl ...)")
