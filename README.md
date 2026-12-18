# srvctl

Server management for a Gentoo (OpenRC) box: set up and look after **mdadm RAID**,
check disk health, catch errors early, and get warned before anything fills up.
Python 3.9+ standard library only — no pip packages.

## Install

```sh
git clone <this repo> srvctl && cd srvctl
sudo sh install.sh
sudo emerge --ask sys-fs/mdadm sys-apps/smartmontools app-portage/gentoolkit   # if missing
```

This puts the program in `/usr/local/lib/srvctl`, the `srvctl` command in
`/usr/local/sbin`, a commented config at `/etc/srvctl.conf` (kept on upgrades),
and history in `/var/lib/srvctl`. `sudo sh install.sh --uninstall` removes the
program and keeps config and history.

Run as root for the full picture — SMART data, `mdadm --detail` and the kernel
log need it. As a normal user the read-only commands still work and say
"needs root" where data is missing.

## Commands

| Command | What it does |
|---|---|
| `srvctl` / `srvctl status` | One screen: arrays and rebuild progress, per-disk SMART health and temperature, filesystems, load, memory, OpenRC problems, Gentoo maintenance, and every alert. |
| `srvctl watch` | Live full-screen dashboard (`?` for keys, `Tab` to move, `e` to enlarge a panel, `q` to quit). |
| `srvctl check [-q]` | Run every check. Exit code **0** ok, **1** warning, **2** critical — ready for cron. `-q` prints nothing when all is well. |
| `srvctl errors` | Disk and I/O errors from the kernel log and SMART error logs, grouped by device. |
| `srvctl raid list` / `detail mdN` | Arrays at a glance / in detail. |
| `srvctl raid disks` | Every disk and whether it can join an array (and why not). |
| `srvctl raid create` | Build a new array — asks for disks, level, filesystem and mount point. |
| `srvctl raid add-disk mdN DISK` | Add a disk: it rebuilds a degraded array or becomes a hot spare. |
| `srvctl raid remove-disk mdN DISK` | Fail and remove a member (refused if it would destroy the array). |
| `srvctl raid replace mdN OLD NEW` | Swap a disk, keeping redundancy while it copies. |
| `srvctl raid scrub mdN [--schedule]` | Check every block now, or print a monthly cron line. |
| `srvctl cpu`/`memory`/`disk`/`network`/`services`/`gentoo` | One section in detail. |
| `srvctl init-config` | Write a fresh commented config. |

Add `--format json` to `status`, `check`, `errors` and the sections for machine-readable output.

## Safety rules for anything that changes disks

* Only **blank, unmounted, unpartitioned whole disks** are offered. The disk
  holding `/`, `/boot` or swap is always refused, with the reason shown.
* Every changing command prints the **exact commands** it will run first.
* You must **type the disk names** to go ahead. Anything else, or Ctrl-C, changes nothing.
* `--dry-run` shows the plan and exits — no root needed.
* If a step fails, nothing after it runs, and you're told which steps completed.
* `/etc/fstab` and `/etc/mdadm.conf` are backed up (`*.srvctl.bak`) before their first
  edit, and lines that already exist are never added twice.

## Walkthrough: mirroring the 1 TB drives

```sh
srvctl raid disks                     # the 2 TB system disk shows "no: system disk (holds /)"
srvctl raid create --dry-run          # pick the 1 TB disks, read the plan, change nothing
sudo srvctl raid create               # same questions, then type the disk names to run it
```

With two 1 TB drives `srvctl` suggests **raid1** (a mirror, 1 TB usable); with three,
**raid5** (2 TB usable); with four, **raid10**. The plan:

1. `mdadm --create` the array (initial sync runs in the background; the array is usable straight away),
2. make an ext4 or XFS filesystem, create the mount point,
3. add an `/etc/fstab` line by UUID with `nofail` (boot carries on if the array is missing), mount it,
4. record the array in `/etc/mdadm.conf` (plus `MAILADDR root` so the monitor can start),
5. `rc-update add mdraid boot` and `rc-update add mdadm default`, and start monitoring.

Watch the initial sync with `srvctl status` or `srvctl watch`.

### Kernel support

If your kernel lacks md RAID, `srvctl raid create` stops and lists the options to turn on
(under *Device Drivers → Multiple devices driver support*): `CONFIG_MD`,
`CONFIG_BLK_DEV_MD`, and `CONFIG_MD_RAID1` (mirror), `CONFIG_MD_RAID456` (raid5/6) or
`CONFIG_MD_RAID10`. Rebuild, reboot, try again.

### Scrubs

Run `srvctl raid scrub md0 --schedule` and put the printed line in `/etc/cron.d/srvctl-scrub`
to check the array monthly. A non-zero mismatch count after a scrub shows up as a warning.

## Checks and thresholds

Edit `/etc/srvctl.conf` (`[thresholds]`). Defaults:

| Check | Warning | Critical |
|---|---|---|
| Array degraded / inactive | | ✔ |
| Array resyncing or rebuilding | ✔ | |
| Scrub mismatches | > 0 | |
| SMART overall health | | FAILED |
| Reallocated / pending / uncorrectable sectors | > 0 | growing |
| Disk temperature | 50 °C | 60 °C |
| Filesystem / inode usage | 80 % | 90 % |
| Predicted full | < 30 days | < 7 days |
| Read-only mount | | ✔ |
| Load average per core | 2.0 | 4.0 |
| OpenRC service crashed/stopped in its runlevel | | ✔ |
| Kernel disk/I-O errors (last 24 h) | any | |
| Last `emerge --sync` | 7 days | 30 days |
| GLSA advisories, pending `._cfg` files, running ≠ installed kernel | ✔ | |

Pending `@world` updates and missing optional tools are shown as **INFO** and never
change the exit code.

**Usage history and the "full by" prediction** come from samples that `status` and
`check` save to `/var/lib/srvctl/history.jsonl`. Run `check` regularly so there's data:

```cron
# /etc/cron.d/srvctl
*/30 * * * * root /usr/local/sbin/srvctl check -q
```

(Email alerts are planned; for now, cron mails any output to root if mail is set up.)

## Development

```sh
python3 -m venv .venv && .venv/bin/pip install pytest
.venv/bin/python -m pytest -q
bin/srvctl status                     # run from the checkout
```

Disk-changing logic is tested through plans and a fake command runner; nothing in the
test suite touches real disks or `/etc`.
