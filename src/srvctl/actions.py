"""One action in the app: form -> plan -> confirm -> run -> result. No drawing here."""

from __future__ import annotations

import threading
from typing import Callable, List, Optional, Sequence, Tuple

from .collectors.blockdev import Eligibility
from .collectors.kernel import load_kconfig, missing_options
from .executor import ExecResult, execute, missing_tools, missing_tools_message, render_plan, tokens_match
from .forms import Checklist, Choice, Form, TextField
from .model import RaidArray
from .raidplan import (
    FILESYSTEMS,
    MIN_DISKS,
    Plan,
    PlanError,
    next_md_name,
    plan_add,
    plan_create,
    plan_remove,
    plan_replace,
    plan_scrub,
    suggest_level,
)
from .serviceplan import plan_restart
from .util import run_cmd

KINDS = ("create", "add", "remove", "replace", "scrub", "restart")
ARRAY_KINDS = ("add", "scrub")
MEMBER_KINDS = ("remove", "replace")
NOT_ROOT = "run srvctl with sudo to do this \u2014 nothing was changed"
MISMATCH = "didn't match \u2014 nothing was changed"
CHANGED = ("the disks or arrays changed since this plan was shown \u2014 nothing was changed. "
           "Open the action again to see a fresh plan.")
Refresh = Callable[[], Tuple[List[RaidArray], List[Eligibility]]]


def run_detached(args, timeout: float = 5.0):
    """Run an action's command in its own session, out of reach of Ctrl-C and SSH hangups."""
    return run_cmd(args, timeout=timeout, new_session=True)
FS_CHOICES = list(FILESYSTEMS) + ["none"]


class ActionFlow:
    """``target`` is "md0" for add/scrub, "md0:sdb" for remove/replace, a service name for restart."""

    def __init__(self, kind: str, target: Optional[str], arrays: List[RaidArray],
                 eligibility: List[Eligibility], root: bool, services: Sequence[str] = (),
                 refresh: Optional[Refresh] = None) -> None:
        if kind not in KINDS:
            raise ValueError("unknown action %r" % kind)
        self.kind = kind
        self.target = target
        self.arrays = list(arrays)
        self.eligibility = list(eligibility)
        self.root = root
        self.services = list(services)
        self.refresh = refresh
        self.state = "form"
        self.form: Optional[Form] = None
        self.message = ""
        self.plan: Optional[Plan] = None
        self.plan_text = ""
        self.lines: List[str] = []
        self.result: Optional[ExecResult] = None
        self.stop_requested = False
        self.level_touched = False

        problem = self._target_problem()
        if problem:
            self._show(problem)
            return
        self.form = self._build_form()
        if self.state == "form" and self.form is None:
            self.submit_form()

    # ------------------------------------------------------------ helpers
    def _show(self, text: str) -> None:
        self.state = "message"
        self.message = text

    def _usable(self) -> List[str]:
        return [e.disk.name for e in self.eligibility if e.ok]

    def _array(self) -> Optional[RaidArray]:
        name = (self.target or "").split(":")[0]
        return next((a for a in self.arrays if a.name == name), None)

    def _member(self) -> str:
        return (self.target or "").partition(":")[2]

    def _target_problem(self) -> str:
        if self.kind == "restart":
            if not self.target:
                return "select a service first"
            if self.target not in self.services:
                return "service %s no longer exists" % self.target
            return ""
        if self.kind == "create":
            if not self._usable():
                return ("no usable disks: a disk must be blank, unmounted and not partitioned "
                        "(see the disk list on the RAID tab for each reason)")
            return ""
        if not self.target:
            return "select an array first" if self.kind in ARRAY_KINDS else "select a disk in an array first"
        if self.kind in MEMBER_KINDS and not self._member():
            return "select a disk in an array first"
        array = self._array()
        if array is None:
            return "array %s no longer exists" % self.target.split(":")[0]
        if self.kind in MEMBER_KINDS and self._member() not in array.members + array.failed + array.spares:
            return "%s no longer exists in %s" % (self._member(), array.name)
        if self.kind in ("add", "replace") and not self._usable():
            return "no usable disks to add: a disk must be blank, unmounted and not partitioned"
        return ""

    def _build_form(self) -> Optional[Form]:
        if self.kind == "create":
            usable = self._usable()
            disks = Checklist([(e.disk.name, e.ok, e.reason) for e in self.eligibility])
            disks.cursor = next(i for i, e in enumerate(self.eligibility) if e.ok)
            fs = Choice(FS_CHOICES, "ext4")
            form = Form([("disks", disks),
                         ("level", Choice(sorted(MIN_DISKS), suggest_level(len(usable)))),
                         ("fs", fs),
                         ("mount", TextField())])
            form.visible = lambda name: not (name == "mount" and fs.value == "none")
            return form
        if self.kind in ("add", "replace"):
            usable = self._usable()
            return Form([("disk", Choice(usable, usable[0]))])
        return None

    def sync_level(self) -> None:
        """Re-suggest the level from the chosen disk count until the user picks one."""
        if self.kind != "create" or self.form is None or self.level_touched:
            return
        count = len(self.form.widget("disks").chosen())
        if count:
            self.form.widget("level").set(suggest_level(count))

    def _pick(self, name: str) -> Eligibility:
        for e in self.eligibility:
            if e.disk.name == name:
                return e
        raise PlanError("disk %s no longer exists" % name)

    def _make_plan(self) -> Plan:
        if self.kind == "restart":
            return plan_restart(self.target or "")
        if self.kind == "create":
            values = self.form.values()
            chosen = [self._pick(name) for name in values["disks"]]
            if not chosen:
                raise PlanError("choose at least one disk (Space to tick)")
            level = values["level"]
            kconfig = load_kconfig()
            if kconfig is not None:
                missing = missing_options(level, kconfig)
                if missing:
                    raise PlanError("your kernel is missing RAID support for %s. Enable these options "
                                    "(Device Drivers -> Multiple devices driver support), rebuild and "
                                    "reboot:\n  %s" % (level, "\n  ".join(missing)))
            fs = None if values["fs"] == "none" else values["fs"]
            mount = (values.get("mount") or "").strip() or None
            return plan_create(level, chosen, fs, mount, next_md_name([a.name for a in self.arrays]))
        array = self._array()
        if self.kind == "scrub":
            return plan_scrub(array)
        if self.kind == "remove":
            return plan_remove(array, self._member())
        new = self._pick(self.form.values()["disk"])
        if self.kind == "add":
            return plan_add(array, new)
        return plan_replace(array, self._member(), new)

    # ------------------------------------------------------------ steps
    def submit_form(self) -> None:
        problem = self._target_problem()
        if problem:
            self._show(problem)
            return
        try:
            self.plan = self._make_plan()
        except PlanError as exc:
            self._show(str(exc))
            return
        missing = missing_tools(self.plan)
        if missing:
            self.plan = None
            self._show(missing_tools_message(missing))
            return
        self.plan_text = render_plan(self.plan)
        self.state = "plan"

    def proceed(self) -> None:
        if self.state != "plan":
            return
        if not self.root:
            self._show(NOT_ROOT)
            return
        self.state = "confirm"
        self.message = ""

    def confirm(self, answer: str) -> bool:
        if self.state != "confirm" or self.plan is None:
            return False
        if self.plan.confirm_tokens:
            ok = tokens_match(answer, self.plan)
        else:
            ok = answer.strip() in ("y", "Y")
        if not ok:
            self.message = MISMATCH
            return False
        if not self._still_current():
            return False
        self.message = ""
        self.state = "running"
        return True

    def _still_current(self) -> bool:
        """Re-read disks and arrays and rebuild the plan; refuse if anything differs from what was shown."""
        if self.refresh is None:
            return True
        try:
            self.arrays, self.eligibility = self.refresh()
        except Exception as exc:
            self._show("could not re-check the disks (%s) \u2014 nothing was changed" % exc)
            return False
        problem = self._target_problem()
        if problem:
            self._show(problem + " \u2014 nothing was changed")
            return False
        try:
            fresh = render_plan(self._make_plan())
        except PlanError as exc:
            self._show("%s \u2014 nothing was changed" % exc)
            return False
        if fresh != self.plan_text:
            self._show(CHANGED)
            return False
        return True

    def start(self, runner=run_detached, thread_factory=threading.Thread) -> None:
        if self.state != "running" or self.plan is None or self.result is not None:
            return

        def work() -> None:
            try:
                self.result = execute(self.plan, runner=runner, echo=self.lines.append,
                                      stop=lambda: self.stop_requested, show_output=True)
            except Exception as exc:  # keep the app alive; report it like a failed step
                self.lines.append("error: %s" % exc)
                self.result = ExecResult(ok=False, output=str(exc))
            self.state = "result"

        thread_factory(target=work, daemon=True).start()

    def request_stop(self) -> None:
        self.stop_requested = True

    def can_quit(self) -> bool:
        return self.state != "running"

    def cancel(self) -> bool:
        return self.state != "running"
