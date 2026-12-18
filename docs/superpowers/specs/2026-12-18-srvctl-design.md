# srvctl — server management CLI for a Gentoo server

Date: 2026-12-18
Status: approved by user 2026-12-18

## Target hardware

- One 2 TB drive: system/boot disk. Must never be offered for RAID (the
  eligibility rule excludes it because it is partitioned and mounted; `create`
  additionally refuses any disk holding `/`, `/boot` or swap, with that reason
  shown).
- The 1 TB drives: intended RAID members (count not yet confirmed). `create`
  suggests a level from the number of eligible disks: 2 → RAID 1, 3 → RAID 5,
  4+ → RAID 10 or RAID 6.

## Intent

One command on the user's Gentoo home server to set up and manage mdadm RAID,
see the health of disks and the system at a glance, catch errors early, and
get usage warnings before something fills up or fails. The server has **no
RAID today**, so creating the first array is a core use case, not an edge case.

## Goals

- `srvctl status` — one-screen colored (green/yellow/red) summary: arrays and
  rebuild progress, per-disk SMART health and temperature, filesystem usage,
  load, memory, failed OpenRC services, Gentoo maintenance state.
- `srvctl watch` — live full-screen dashboard (btop-style), ported from srvmon.
- `srvctl raid` — `list`, `detail`, `create`, `add-disk`, `remove-disk`,
  `replace`, `scrub` for mdadm arrays.
- `srvctl check` — every health check; exit code 0 ok / 1 warning / 2 critical,
  suitable for cron.
- `srvctl errors` — recent disk/I/O errors from kernel log, SMART error logs and
  mdadm events, grouped by device.
- `/etc/srvctl.conf` — thresholds (e.g. disk warn 80 / crit 90 %, temp warn
  50 °C) and settings.
- Gentoo checks: sync age, pending `@world` updates, GLSA advisories, pending
  `._cfg` config updates.
- Disk-fill trend: growth rate per filesystem and a predicted "full by" date.

## Non-goals (this version)

- Email / push alerts (planned next; `check`'s exit code is the hook for it).
- Hardware RAID, ZFS, btrfs RAID.
- Putting the root filesystem or `/boot` on RAID (needs initramfs/bootloader
  work; out of scope).
- Managing more than one server.

## Anti-goals

- Never destroys data on a guess. Any command that writes to disks or arrays
  must show the exact commands it will run and require confirmation; disk
  wipes require typing the device names.
- Never breaks srvmon or Ankaa-2.
- Must not require pip packages or anything outside a stock Gentoo install
  plus `sys-fs/mdadm` and `sys-apps/smartmontools`.

## Constraints

- Gentoo, OpenRC (assumed; user accepted the OpenRC framing). Python 3 stdlib only.
- Custom kernels may lack md support: `srvctl` must detect missing
  `CONFIG_MD`, `CONFIG_BLK_DEV_MD`, `CONFIG_MD_RAID1`, `CONFIG_MD_RAID456`,
  `CONFIG_MD_RAID10` etc. (via `/proc/config.gz`, `/usr/src/linux/.config`, or
  `/proc/mdstat` presence + `modprobe -n`) and print which options to enable.
- Gentoo has no default system logger; error collection must work from the
  kernel ring buffer (`dmesg`) and fall back gracefully when
  `/var/log/messages` is absent.
- SMART and mdadm need root. Read-only commands run as a normal user and show
  "needs root" where data is unavailable; changing commands refuse without root.

## Approaches considered

1. **mdadm** — chosen by the user. In-kernel, mature, any filesystem on top,
   nothing to rebuild on kernel updates. Silent corruption is caught by
   scheduled scrubs, not inline.
2. **ZFS** — rejected: out-of-tree module rebuilt each kernel update, can lag
   new kernels, RAM-hungry.
3. **btrfs RAID** — rejected: RAID 5/6 still unsafe, leaving only mirroring.

Code structure (builder's call, stated to the user): new project `srvctl`
that copies srvmon's TUI engine and its portable collectors (cpu, memory,
disk, network, processes, sensors, raid) and adds Gentoo-specific
collectors (OpenRC services, portage, kernel log). srvmon stays untouched.

## Design

### `srvctl raid create` (interactive)

1. Preflight: root, `mdadm` installed, kernel md support (see Constraints).
2. List **eligible** disks only: whole disks that are unmounted, not in an
   array, not swap, no partitions, no filesystem/RAID signature (`lsblk -J`,
   `blkid`, `wipefs -n`). Ineligible disks are listed with the reason.
3. Choose level (1, 5, 6, 10, 0 with a warning that 0 has no redundancy) and
   disks; enforce minimum disk counts; warn on size mismatch (array capped to
   smallest disk).
4. Optionally: filesystem (ext4 or xfs), mount point, `/etc/fstab` entry by
   UUID with `nofail`.
5. Show the full command plan (mdadm --create, mkfs, fstab line, mdadm.conf
   line, `rc-update add mdadm default`), then require typing the device names
   to proceed.
6. Run, then: append `ARRAY` line to `/etc/mdadm.conf` (backup first), enable
   OpenRC `mdadm` monitoring service, report initial sync progress.

`--dry-run` on every changing command prints the plan and exits.

### Other raid commands

- `list` / `detail` — parse `/proc/mdstat` and `mdadm --detail`.
- `add-disk` (spare or grow), `remove-disk` (fail + remove), `replace`
  (`mdadm --replace` when a spare is available, else fail/remove/add), all with
  plan + confirm and the same disk-eligibility rules.
- `scrub` — `echo check > /sys/block/mdX/md/sync_action`; show progress and
  `mismatch_cnt` result. `scrub --schedule` prints/installs a monthly cron line.

### Health checks (`check`, feeds `status` and `watch`)

| Check | Source | Default warn / crit |
|---|---|---|
| Array state | /proc/mdstat, mdadm --detail | degraded = crit, resync/recover = warn |
| Scrub mismatches | sysfs mismatch_cnt | >0 warn |
| SMART overall | smartctl -j -H -A | FAILED = crit |
| Reallocated / pending sectors | smartctl attrs | >0 warn, growing = crit |
| Disk temperature | smartctl | 50 / 60 °C |
| Filesystem usage | statvfs | 80 / 90 % |
| Inode usage | statvfs | 80 / 90 % |
| Full-by prediction | history samples | <30 days warn / <7 crit |
| Read-only mounts | /proc/mounts | crit |
| Load / memory / swap | /proc | load > 2×cores warn |
| OpenRC services | rc-status --all | crashed/stopped-in-runlevel = crit |
| Kernel I/O errors | dmesg | any in last 24 h warn |
| Portage sync age | /var/db/repos/gentoo/metadata/timestamp.chk | 7 / 30 days |
| Pending @world updates | `emerge -puDN @world` (cached, background) | >0 info |
| GLSA | `glsa-check -t all` (if gentoolkit present) | any = warn |
| Config updates | `._cfg*` files under /etc | any = warn |
| Kernel mismatch | running vs /usr/src/linux | warn |

Missing tools (smartctl, glsa-check) show as "unavailable — install X", never
as a failure.

### History

Each `check`/`status`/`watch` run appends a small sample (fs usage, SMART
counters) to `/var/lib/srvctl/history.jsonl` (rotated, ~90 days). Used for
fill prediction and "growing" SMART counters.

### Install

Gentoo blocks system-wide pip (PEP 668). Ship `install.sh` that copies the
package to `/usr/local/lib/srvctl` with a `/usr/local/sbin/srvctl` wrapper and
example config. A local-overlay ebuild can come later.

## Left to the builder

TUI layout details (reuse srvmon's), exact parsing code, colors, test
fixtures. Tests use captured sample outputs (`/proc/mdstat`, `mdadm --detail`,
`smartctl -j`, `rc-status`, `lsblk -J`) for every parser and planner; changing
commands are tested via `--dry-run` plan output, with an optional loop-device
integration test run manually as root.

## Calls made by Claude (user confirmed 2026-12-18)

- OpenRC assumed as init system.
- Root/`/boot` on RAID excluded.
- Disk-eligibility rule: only blank, unmounted whole disks are offered.
- Filesystem choices limited to ext4/xfs; fstab uses `nofail`.
- Install via `install.sh` to `/usr/local`, not pip or ebuild.
- History stored in `/var/lib/srvctl/history.jsonl`.
