# srvctl app: one full-screen TUI for managing the server

Date: 2026-12-18
Status: draft. The user approved the approach and outline on 2026-12-18; this
document waits for their approval.

## Intent

The user wants to look after ankaa-2 (Gentoo, OpenRC) from one full-screen app,
without remembering `srvctl raid …` commands and flags. Today `srvctl watch` is
a view-only dashboard, and every change is a separate typed command. The app
merges the two: the dashboard plus actions, all with the existing safety rules.
ankaa-2 has no RAID yet, so creating the first array will likely be the first
thing the user does in it.

## Goals

- `srvctl` with no arguments opens the app when stdin and stdout are a
  terminal. When they are not (cron, pipes), it prints `status` as it does today.
- Tabs along the top: **Overview**, **RAID**, **Disks**, **Services**,
  **Gentoo**, **Errors**. Switch with `1`–`6` or Left/Right. `?` shows the keys
  for the current tab. `q` quits.
- **RAID actions** from the RAID tab: create (`c`), add disk (`a`), remove disk
  (`x`), replace (`R`), scrub (`s`), each on the selected array or disk.
- **Restart a service** from the Services tab: select it and press `r`.
- Every action goes form → plan screen → confirm → live output → back to the
  tab, with fresh data.

## Non-goals

- Starting, stopping, enabling or disabling services. Only restart for now.
- Running emerge, syncing or applying updates. The Gentoo tab is view-only.
- Killing processes, editing config, or managing more than one server.
- Email/push alerts (still the next separate project).

## Anti-goals

- The app must never be less safe than the CLI. It uses the same planners
  (`raidplan.py`) and executor (`executor.py`), the same disk-eligibility rule,
  and the same typed confirmation. No action runs without the plan on screen.
- Esc, `q` or Ctrl-C before confirming must change nothing.
- No new dependencies: Python stdlib `curses` only, like today.
- `srvctl status`, `check`, `raid …` and the other commands keep working as they do now.

## Approach

Approaches considered:

1. **Extend the existing `watch` dashboard into the app** (chosen). It reuses
   the curses engine, panels, colours and snapshot loop already in `tui.py`, and
   calls the existing planners and executor for actions.
2. **A separate menu-driven program** (whiptail/dialog style). Rejected: it
   duplicates the dashboard, and `dialog` isn't part of a stock install.
3. **A web UI.** Rejected: it needs a server and auth, and the user asked for a TUI.

## Design

### Tabs

| Tab | Shows | Actions |
|---|---|---|
| Overview | Today's `watch` dashboard, unchanged (panels, `e` to enlarge, sort, filter) | none |
| RAID | Arrays (level, state, sync progress, members, spares, failed). Below them, every disk with eligibility and reason, as in `srvctl raid disks` | `c` create, `a` add disk to selected array, `x` remove selected member, `R` replace selected member, `s` scrub selected array |
| Disks | Per-disk SMART health, temperature, reallocated/pending counts; filesystems with usage and full-by date | none |
| Services | `rc-status --all` entries grouped by runlevel; problem services (crashed/stopped in a watched runlevel) highlighted and listed first | `r` restart selected |
| Gentoo | Sync age, pending updates, GLSAs, `._cfg` files, kernel mismatch | none |
| Errors | `srvctl errors` output grouped by device, scrollable | none |

Up/Down (`j`/`k`) move the selection in list tabs. Data refreshes in the
background, as `watch` does now. The selection stays on the same array, disk
or service by name across refreshes.

`srvctl watch` keeps working and opens the app on the Overview tab.

### Action flow

1. **Form.** Asks only what the CLI would ask, inside the app:
   - Create: disks as a checklist with only eligible disks selectable
     (ineligible disks are shown greyed out with the reason). Then level
     (defaulting to `suggest_level`), filesystem (none/ext4/xfs) and mount
     point (text field, shown only when a filesystem is chosen).
   - Add disk: pick an eligible disk.
   - Replace: pick the new disk. The old one is the selected member.
   - Remove, scrub, restart: no form.
2. **Plan screen.** Shows `render_plan(plan)` (the steps, exact commands and
   warnings). Planner errors (`PlanError`) and missing kernel support are shown
   here instead of a plan, and nothing can be run.
3. **Confirm.**
   - RAID actions: type the confirm tokens (disk names), exactly as the CLI
     does, checked with the same rule as `executor.confirm`.
   - Service restart: press `y`. Exception: services that can cut the user's
     own connection (`sshd`, `tailscale`/`tailscaled`, `net.*`,
     `NetworkManager`, `dhcpcd`) need the service name typed, plus a warning
     that an SSH session may drop. If it drops, the restart still runs, because
     `rc-service` returns quickly.
4. **Run.** The plan runs in a background thread through `executor.execute`
   with an `echo` callback. Output lines appear live, with the current step
   marked. Quitting is blocked while steps run. Ctrl-C asks once ("stop after
   the current step?"), because killing `mdadm`/`mkfs` mid-step is worse than
   letting it finish.
5. **Result.** Shows success, or which step failed and what didn't run (the
   executor already reports this). A key returns to the tab, and the data
   refreshes at once.

A service restart is a `Plan` with one step: `rc-service <name> restart`. That
way it uses the same plan screen and executor as RAID actions. It goes in a
new `serviceplan.py` (or a function in `raidplan.py`; builder's call).

### Without root

All tabs show what they can, with "needs root" where data is missing, as now.
Action keys still open the form and plan screen, so the user can see what
would happen, like `--dry-run`. The confirm step is replaced by "run srvctl
with sudo to do this", and nothing runs.

## Constraints

- Python 3.9+ stdlib, curses, Gentoo/OpenRC; installed by `install.sh` as today.
- Usable down to 80×24. Below that, show a "terminal too small" message, as
  the dashboard does now.
- Works over SSH in a plain terminal, with no mouse required.

## Calls made by Claude (for the user to check)

- `srvctl` with no arguments opens the app only on a terminal; otherwise it
  prints the status summary, so cron and pipes see no change.
- Only restart for services, not start/stop/enable (that's what was asked for).
- A plain `y` confirms restarts. Services that can cut your connection need
  their name typed.
- Without root, actions show the plan but won't run.
- While an action runs you can't quit; Ctrl-C stops after the current step.
- The Gentoo tab stays view-only (no emerge from the app).

## Left to the builder

Splitting `tui.py` into tab/form/screen modules; exact layout and colours;
form widget details. Tests follow the existing pattern in
`tests/test_tui_content.py`: test the content builders, form state and
action-flow state machine without curses, using the existing fixtures. Test
the service-restart plan and the connection-critical rule directly.
