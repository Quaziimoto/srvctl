# srvctl App (TUI) Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Turn `srvctl watch` into a tabbed full-screen app that also runs RAID actions and service restarts, through the existing plan → confirm → execute safety path.

**Architecture:** All logic that can be tested without curses goes in new UI-free modules: `serviceplan.py` (restart plans), `forms.py` (form widget state), `actions.py` (the form → plan → confirm → run → result state machine) and `tabs.py` (tab content and selection). A new `app.py` subclasses the existing `tui.Dashboard`. It adds the tab bar and key routing, and draws forms and action screens; the Overview tab is the existing dashboard, unchanged. Actions run in a background thread through `executor.execute`.

**Tech Stack:** Python 3.9+ stdlib only (`curses`, `threading`, `dataclasses`), pytest via `.venv/bin/pytest`.

**Spec:** `docs/superpowers/specs/2026-12-18-srvctl-tui-design.md`

## Global Constraints

- Python 3.9+ standard library only; no pip packages. `curses` for the UI.
- The app must never be less safe than the CLI: same planners (`raidplan.py`), same executor (`executor.py`), same eligibility rule, same typed confirmation for RAID actions.
- Esc, `q` or Ctrl-C before confirming changes nothing.
- `srvctl status`, `check`, `errors`, `raid …` and the section commands behave exactly as before. Their existing tests stay green.
- `srvctl` with no arguments opens the app only when stdin and stdout are both a TTY; otherwise it runs `status`.
- Tabs, in this order: Overview, RAID, Disks, Services, Gentoo, Errors. Keys `1`–`6` and Left/Right switch tabs; `?` shows help for the current tab; `q` quits.
- RAID keys: `c` create, `a` add disk, `x` remove member, `R` replace member, `s` scrub. Services key: `r` restart.
- Connection-critical services: `sshd`, `tailscale`, `tailscaled`, any `net.*`, `NetworkManager`, `dhcpcd`.
- The Overview tab keeps its current 40×10 minimum. Every other tab and action screen needs 80×24 and otherwise shows `terminal too small (need at least 80x24)`.
- Run tests with `.venv/bin/pytest -q` from the repo root.

## Review Focus

1. **The selected array, disk or service disappears before the action runs** (a refresh removes it, or a disk gets pulled). Expect a message saying it no longer exists, and nothing runs. Pinned in Task 4 (`test_target_vanished_blocks_plan`).
2. **Nothing to act on:** no arrays yet (ankaa-2 today), or no eligible disks. Expect `a`/`x`/`R`/`s` to show a hint instead of an empty form, and create to explain why no disk qualifies. Pinned in Task 4 (`test_no_array_selected_hint`, `test_create_without_eligible_disks`).
3. **Confirmation typed loosely** (`/dev/sdb sdc`, commas, extra spaces) or wrongly. Loose forms are accepted by the same rule as the CLI. A wrong answer stays on the confirm screen with "didn't match — nothing was changed". Pinned in Task 4 (`test_confirm_accepts_dev_prefix_and_commas`, `test_confirm_mismatch_stays`).
4. **Ctrl-C or quitting while steps run.** Expect it to finish the current step, run nothing more, and report what completed. Pinned in Task 1 (`test_stop_between_steps`) and Task 4 (`test_quit_blocked_while_running`).
5. **Terminal resized during a form or a run.** Expect a redraw with no crash and no lost form state; the run continues. Pinned in Task 6 (`test_resize_keeps_flow_state`).

---

### Task 1: Executor stop hook, step output, shared helpers

**Files:**
- Modify: `src/srvctl/executor.py`, `src/srvctl/raidplan.py`, `src/srvctl/cli.py`
- Test: `tests/test_executor.py`, `tests/test_raidplan.py`

**Interfaces:**
- Produces: `execute(plan, runner=run_cmd, fs_ops=None, echo=None, stop: Optional[Callable[[], bool]] = None, show_output: bool = False) -> ExecResult`. `ExecResult` gains `stopped: bool = False`.
- Produces: `executor.tokens_match(answer: str, plan: Plan) -> bool` (the rule `confirm` already uses, made public; `confirm` calls it).
- Produces: `raidplan.md_members(arrays: List[RaidArray]) -> Dict[str, str]` (moved from `cli._md_members`; cli imports it).

- [ ] **Step 1: Write failing tests** in `tests/test_executor.py`:
  - `test_stop_between_steps`: a 3-step argv plan, fake runner. `stop` returns True after the first step has run. Assert `result.ok is False`, `result.stopped is True`, `result.done == [0]`, the runner was called once, and the output contains `"stopped before step 2"` and `"not run: 2, 3"`.
  - `test_show_output_echoes_stdout`: runner returns `(0, "line1\nline2\n", "")`. With `show_output=True`, echo receives `"    line1"` and `"    line2"`. With the default, it receives neither.
  - `test_show_output_caps_lines`: 50 stdout lines produce at most 20 echoed lines, the last being `"    … 30 more lines"`.
  - `test_tokens_match`: `tokens_match("/dev/sdb, sdc", plan)` is True for tokens `["sdb", "sdc"]`; `"sdb"` is False; `"sdb sdc sdd"` is False.

  In `tests/test_raidplan.py`, add `test_md_members` (members, failed and spares all map to the array name).
- [ ] **Step 2: Run** `.venv/bin/pytest -q tests/test_executor.py tests/test_raidplan.py`. Expected: the new tests FAIL.
- [ ] **Step 3: Implement.** Check `stop()` before each step except the first. When it returns True, set `stopped`, `ok=False`, say `"stopped before step N"`, then the existing not-run/completed lines. When `show_output` is set, after a successful argv step echo up to 19 stdout lines, indented 4 spaces, plus the "… K more lines" line. Move `_md_members` to `raidplan.md_members`, and update `cli.py`.
- [ ] **Step 4: Run** `.venv/bin/pytest -q`. Expected: all pass (196 existing + new).
- [ ] **Step 5: Commit** `executor: stop hook, step output, public token match`.

### Task 2: Service restart plans

**Files:**
- Create: `src/srvctl/serviceplan.py`
- Test: `tests/test_serviceplan.py`

**Interfaces:**
- Produces: `CONNECTION_CRITICAL = ("sshd", "tailscale", "tailscaled", "NetworkManager", "dhcpcd")`; `cuts_connection(name: str) -> bool` (also True for `net.*`); `plan_restart(name: str) -> Plan`.

- [ ] **Step 1: Write failing tests:**
  - `test_plan_restart_normal`: `plan_restart("nginx")` has title `"Restart service nginx"`, one step whose `argv == ["rc-service", "nginx", "restart"]`, `confirm_tokens == []` and no warnings.
  - `test_plan_restart_critical`: `plan_restart("sshd")` has `confirm_tokens == ["sshd"]` and a warning containing `"may drop your SSH session"`.
  - `test_cuts_connection`: True for `sshd`, `tailscale`, `net.eth0`, `net.lo`, `dhcpcd`, `NetworkManager`. False for `nginx`, `netmount`, `sshd-extra`.
  - `test_plan_restart_rejects_bad_name`: names containing `/`, spaces, or starting with `-` raise `PlanError`.
- [ ] **Step 2: Run** `.venv/bin/pytest -q tests/test_serviceplan.py`. Expected: FAIL (module missing).
- [ ] **Step 3: Implement** in `serviceplan.py` using `raidplan.Plan`, `Step` and `PlanError`. Validate names against `^[A-Za-z0-9][A-Za-z0-9._@-]*$`. An empty `confirm_tokens` means "press y"; Task 4 relies on this.
- [ ] **Step 4: Run** the tests. Expected: PASS.
- [ ] **Step 5: Commit** `serviceplan: restart plans with connection-critical guard`.

### Task 3: Form widgets (UI-free)

**Files:**
- Create: `src/srvctl/forms.py`
- Test: `tests/test_forms.py`

**Interfaces:**
- Produces: `Checklist(items: List[Tuple[str, bool, str]])` (label, enabled, reason) with `.cursor`, `.move(delta)`, `.toggle()` (no-op on disabled items) and `.chosen() -> List[str]`.
- Produces: `Choice(options: List[str], default: str)` with `.move(delta)` and `.value`.
- Produces: `TextField(value: str = "", limit: int = 120)` with `.key(ch: int)` (printable inserts; Backspace codes 8, 127 and `curses.KEY_BACKSPACE` delete) and `.value`.
- Produces: `Form(fields: List[Tuple[str, object]])` (name, widget) with `.focus`, `.next()`, `.prev()`, `.visible(name)` (overridable predicate) and `.values() -> Dict[str, object]`.

- [ ] **Step 1: Write failing tests:** `test_checklist_skips_disabled_on_toggle`, `test_checklist_move_clamps`, `test_choice_default_and_wrap`, `test_textfield_edit_and_limit`, and `test_form_hidden_field_skipped`. The last builds a form with `fs` and `mount` and a predicate hiding `mount` when `fs == "none"`; `next()` from `fs` goes past `mount`, and `values()` omits it.
- [ ] **Step 2: Run** `.venv/bin/pytest -q tests/test_forms.py`. Expected: FAIL.
- [ ] **Step 3: Implement** `forms.py`. No curses import except key constants, through `getattr(curses, "KEY_BACKSPACE", 263)`.
- [ ] **Step 4: Run** the tests. Expected: PASS.
- [ ] **Step 5: Commit** `forms: checklist, choice and text field state`.

### Task 4: Action flow state machine (UI-free)

**Files:**
- Create: `src/srvctl/actions.py`
- Test: `tests/test_actions.py`

**Interfaces:**
- Consumes: `raidplan.plan_create/plan_add/plan_remove/plan_replace/plan_scrub/suggest_level/next_md_name/md_members/MIN_DISKS/FILESYSTEMS`, `serviceplan.plan_restart`, `executor.execute/tokens_match/render_plan`, `kernel.load_kconfig/missing_options`, `forms.*`.
- Produces: `ActionFlow(kind: str, target: Optional[str], arrays: List[RaidArray], eligibility: List[Eligibility], root: bool, services: List[str] = ())`, where `kind` is one of `create, add, remove, replace, scrub, restart`.
  - `.state`: `"form" | "message" | "plan" | "confirm" | "running" | "result"`.
  - `.form`: a `Form` or None. `.message`: str. `.plan`: a `Plan` or None. `.plan_text`: str. `.lines`: List[str] (live output). `.result`: an `ExecResult` or None.
  - `.submit_form()` builds the plan, moving to `plan`, or to `message` on `PlanError`, missing kernel options or a vanished target.
  - `.proceed()` moves `plan → confirm`. Without root it moves to `message` with `"run srvctl with sudo to do this — nothing was changed"`.
  - `.confirm(answer: str) -> bool`. For an empty `confirm_tokens`, `answer` must be `"y"` or `"Y"`.
  - `.start(runner=run_cmd, thread_factory=threading.Thread)` runs `execute(..., echo=self.lines.append, stop=lambda: self.stop_requested, show_output=True)` in the thread and sets `state="result"` when done.
  - `.request_stop()`, `.can_quit() -> bool` (False while `running`), `.cancel() -> bool` (True and no side effects in any state except `running`).

- [ ] **Step 1: Write failing tests.** Use fixture arrays and `Eligibility` lists built as in `tests/test_raidplan.py`, plus a fake runner and a thread factory that runs the target synchronously:
  - `test_create_flow_builds_plan`: two eligible disks, both chosen. `level` defaults to `"raid1"`, fs `ext4`, mount `/srv/data`. `submit_form()` moves to `plan`, `plan_text` contains `"mdadm --create"`, and `plan.confirm_tokens == ["sdb", "sdc"]`.
  - `test_create_without_eligible_disks`: no eligible disks. The flow starts in `message`, and the text contains `"no usable disks"`.
  - `test_create_kernel_missing`: patch `load_kconfig` to return a config without `CONFIG_MD_RAID1`. `submit_form()` moves to `message`, which lists `CONFIG_MD_RAID1`.
  - `test_no_array_selected_hint`: kind `scrub` with `target=None` starts in `message`: `"select an array first"`.
  - `test_target_vanished_blocks_plan`: kind `remove`, target `md0:sdb`, with `arrays=[]`, starts in `message` containing `"no longer exists"`.
  - `test_confirm_accepts_dev_prefix_and_commas`: `confirm("/dev/sdb, sdc")` returns True and moves to `running`.
  - `test_confirm_mismatch_stays`: `confirm("sdb")` returns False, the state stays `confirm`, and `message == "didn't match — nothing was changed"`.
  - `test_restart_confirm_y_and_critical`: for `nginx`, `"y"` is accepted. For `sshd`, `"y"` is rejected and `"sshd"` is accepted.
  - `test_not_root_never_runs`: `root=False`. `proceed()` moves to `message`, and the runner is never called.
  - `test_quit_blocked_while_running` and `test_cancel_before_run_has_no_side_effects`: the runner call count is 0 after cancel from `form`, `plan` and `confirm`.
  - `test_run_result_reports_failure`: the runner fails on step 2, the state ends as `result`, and `lines` contains `"step 2"` and `"failed"`.
- [ ] **Step 2: Run** `.venv/bin/pytest -q tests/test_actions.py`. Expected: FAIL.
- [ ] **Step 3: Implement** `actions.py`.
  - The target format is `"md0"` for array kinds and `"md0:sdb"` for remove/replace (array:member). For restart it is the service name.
  - Look the target up in `arrays`/`services` on construction and again in `submit_form()`.
  - Forms: create = `disks` Checklist (eligible enabled, others greyed with their reason), `level` Choice (default `suggest_level` of the number of eligible disks; it re-defaults when the chosen count changes, until the user moves it), `fs` Choice `["ext4", "xfs", "none"]`, and `mount` TextField hidden when fs is `none`. add/replace = `disk` Choice of eligible disk names. remove/scrub/restart = no form, so the constructor goes straight to `submit_form()`.
- [ ] **Step 4: Run** `.venv/bin/pytest -q`. Expected: all pass.
- [ ] **Step 5: Commit** `actions: form → plan → confirm → run flow`.

### Task 5: Tab content and selection (UI-free)

**Files:**
- Create: `src/srvctl/tabs.py`
- Test: `tests/test_tabs.py`

**Interfaces:**
- Consumes: `Snapshot`, `Eligibility`, `renderers.errors_text`, `tui.Line`.
- Produces: `TABS = ("overview", "raid", "disks", "services", "gentoo", "errors")` and `TAB_TITLES` (`"Overview"`, `"RAID"`, `"Disks"`, `"Services"`, `"Gentoo"`, `"Errors"`).
- Produces: `TabView(lines: List[Line], items: List[str], item_rows: List[int])`. `items` holds the selectable keys (`"md0"`, `"md0:sdb"`, disk `"sdd"`, or a service name), and `item_rows[i]` is the line index of `items[i]`.
- Produces: `raid_view(snap, eligibility, width) -> TabView`, `disks_view(snap, samples, cfg, width) -> TabView`, `services_view(snap, width) -> TabView`, `gentoo_view(snap, width) -> TabView`, `errors_view(snap, width) -> TabView`.
- Produces: `Selection` with `.key: Optional[str]`, `.move(view, delta)` and `.sync(view)`. `sync` keeps the same key if it's still present; otherwise it clamps to the nearest index, or None when empty.

- [ ] **Step 1: Write failing tests.** Reuse `_snapshot()` from `tests/test_tui_content.py` by moving it to `tests/fixtures_snapshot.py` and importing it in both files:
  - `test_raid_view_items`: items are `["md0", "md0:sdb", "md0:sdc", "md1", "md1:sdd", "md1:sde", "md1:sdf"]`, then a disks section whose lines include `"usable"` or `"no: <reason>"`. With no arrays, the first line contains `"No arrays yet — press c to create one"`.
  - `test_services_view_problems_first`: a crashed `sshd` is listed first, tagged `"crit"`, before the runlevel groups.
  - `test_services_view_unavailable`: `ServiceReport(available=False, note="rc-status not found")` gives one line with that note and no items.
  - `test_selection_survives_reorder`: select `"md1"`. A new view puts `md1` at a different index, and after `sync` the key is still `"md1"`. Once `md1` is gone, `sync` moves to the neighbouring item.
  - `test_errors_view_matches_cli`: the line texts joined equal `errors_text(snap)` lines.
  - `test_views_fit_width`: no line is longer than `width` for width 80.
- [ ] **Step 2: Run** `.venv/bin/pytest -q tests/test_tabs.py`. Expected: FAIL.
- [ ] **Step 3: Implement** `tabs.py`. Colour tags are those `Dashboard._attr` knows (`ok`, `warn`, `crit`, `dim`, `title`, …; check `tui.py` before adding one). The Disks view reuses the SMART and filesystem data the Overview panels use, with the full-by date from `history`. The Gentoo view uses the same data as `_gentoo_content`.
- [ ] **Step 4: Run** `.venv/bin/pytest -q`. Expected: all pass.
- [ ] **Step 5: Commit** `tabs: RAID, disks, services, gentoo, errors views`.

### Task 6: The app (curses shell) and CLI wiring

**Files:**
- Create: `src/srvctl/app.py`
- Modify: `src/srvctl/cli.py`, `src/srvctl/tui.py` (only to make `_handle_key` overridable without behaviour change, if needed)
- Test: `tests/test_app.py`, `tests/test_cli.py`

**Interfaces:**
- Consumes: `tui.Dashboard`, `tabs.*`, `actions.ActionFlow`, `blockdev.list_disks`, `raidplan.md_members`, `snapshot.is_root`.
- Produces: `App(Dashboard)` with `.tab: str`, `.flow: Optional[ActionFlow]`, `.handle_key(key: int) -> bool` (returns False to quit) and `run_app(cfg, refresh=None, color=True, tab="overview")`.

Behaviour:
- Row 0 is the tab bar (`1 Overview  2 RAID …`, current tab highlighted). Below it, the Overview tab draws the existing dashboard and the other tabs draw their `TabView` with the selected row highlighted.
- When `flow` is set, it is drawn as a centred box over the tab: the form, `plan_text`, the confirm prompt (a line edited with `forms.TextField`), live `lines` with a spinner, or the result. Esc cancels, except while running.
- Key routing order: flow keys when a flow is open; then the global keys `q`, `1`–`6`, Left/Right and `?`; then tab keys. On Overview, the tab keys are the existing `Dashboard._handle_key` (unchanged, except that Esc no longer quits). RAID and Services use the action keys from Global Constraints plus Up/Down/`j`/`k`.
- Eligibility comes from `list_disks(md_members=md_members(snapshot.raid))`. It refreshes when entering the RAID tab, when a flow opens, and after a flow finishes, never on the fast tick.
- After a flow reaches `result` and the user dismisses it, force a refresh (`self._last_collect = 0.0`, `self.worker.kick()`).
- Ctrl-C while running calls `flow.request_stop()` and shows "stopping after the current step…". Elsewhere it acts like `q`, unless a flow is open, in which case it cancels the flow.
- CLI: with no command, use `"app"` when `sys.stdin.isatty() and sys.stdout.isatty()`, else `"status"`. `srvctl watch` calls `run_app(..., tab="overview")`. Add `srvctl app` as an explicit subcommand with the same TTY check and message as `watch`.

- [ ] **Step 1: Write failing tests** in `tests/test_app.py`. Construct `App(AppConfig(), color=False)` without curses, set `.snapshot` from the fixture, and stub `list_disks`:
  - `test_number_keys_switch_tabs`: `handle_key(ord("4"))` sets `tab == "services"`; Right from `errors` wraps to `overview`.
  - `test_r_means_refresh_on_overview_restart_on_services`: on Overview, `r` leaves `flow` None. On Services, with `sshd` selected, it opens a `restart` flow targeting `sshd`.
  - `test_action_keys_open_flows`: on RAID, with `md0` selected, `s` opens a `scrub` flow on `md0`. With `md0:sdb` selected, `x` opens `remove` on `md0:sdb`, and `c` opens `create`.
  - `test_esc_cancels_flow_not_app`: with a flow open, Esc closes it and `handle_key` returns True.
  - `test_q_ignored_while_running`: with the flow state `running`, `q` returns True and the flow stays open.
  - `test_resize_keeps_flow_state`: in a create flow with one disk toggled, `handle_key(curses.KEY_RESIZE)` leaves the same `flow` object and the same `chosen()`.

  In `tests/test_cli.py`:
  - `test_no_command_non_tty_runs_status`: patch the TTY checks to False. `main([])` prints the status summary.
  - `test_no_command_tty_opens_app`: patch the TTYs True and `run_app` to record its call. `main([])` calls it with `tab="overview"`.
- [ ] **Step 2: Run** `.venv/bin/pytest -q tests/test_app.py tests/test_cli.py`. Expected: the new tests FAIL.
- [ ] **Step 3: Implement** `app.py` and the CLI change. Keep drawing code separate from `handle_key` so the tests above never touch curses.
- [ ] **Step 4: Run** `.venv/bin/pytest -q`. Expected: all pass.
- [ ] **Step 5: Manual check, locally** in a real terminal (`.venv/bin/python -m srvctl`): every tab renders at 80×24 and full size; the too-small message appears at 79×23 on non-Overview tabs; `c` on RAID walks form → plan (no root, so it ends at the "run with sudo" message); Esc backs out at every step; resizing mid-form keeps the form.
- [ ] **Step 6: Commit** `app: tabbed TUI with RAID actions and service restart`.

### Task 7: Docs, install, and the real box

**Files:**
- Modify: `README.md`, `src/srvctl/tui.py` (`_help` text, if the app reuses it), `tests/test_install.py` (only if install.sh needs a new file listed)

- [ ] **Step 1: Update the README.** `srvctl` (no args) opens the app. Add a tab/key table matching Global Constraints, the action flow in four lines, and the restart confirmation rule. Change the walkthrough to use the app (`sudo srvctl` → RAID tab → `c`) and keep the CLI commands as the alternative.
- [ ] **Step 2: Run** `.venv/bin/pytest -q`. Expected: all pass, including `test_install.py` (install.sh copies the whole package, so the new modules are included; confirm the test still passes).
- [ ] **Step 3: Commit** `docs: the srvctl app`.
- [ ] **Step 4: On ankaa-2, with the user:** copy the repo over, `sudo sh install.sh`, run `sudo srvctl`. Check every tab with real data. Restart a harmless service (e.g. `cronie` or whatever `rc-status` lists), and confirm `sshd` asks for its name. Open RAID → `c`, check the 2 TB disk is greyed with its reason, and Esc out without creating anything. Creating the real array is the user's decision, not part of this task.
