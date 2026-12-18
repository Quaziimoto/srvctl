import os

from srvctl.collectors.blockdev import classify_disks, normalize_device, parse_lsblk

FIX = os.path.join(os.path.dirname(__file__), "fixtures")


def disks():
    with open(os.path.join(FIX, "lsblk_gentoo.json")) as fh:
        return parse_lsblk(fh.read())


def classified(md_members=None, swaps=None, signatures=None):
    result = classify_disks(disks(), md_members or {}, swaps or set(), signatures or {})
    return {e.disk.name: e for e in result}


def test_parse_skips_virtual_disks():
    names = [d.name for d in disks()]
    assert "zram0" not in names
    assert names[:2] == ["sda", "sdb"]
    sda = disks()[0]
    assert sda.children == ["sda1", "sda2", "sda3"]
    assert sda.size == 2000398934016
    assert sorted(sda.mountpoints) == ["/", "/boot", "[SWAP]"]


def test_boot_disk_refused():
    e = classified(swaps={"sda2"})["sda"]
    assert e.ok is False
    assert e.reason == "system disk (holds /)"


def test_blank_disks_eligible():
    c = classified()
    assert all(c[n].ok for n in ("sdb", "sdc", "sdd"))


def test_signature_disk_refused():
    e = classified()["sde"]
    assert e.ok is False
    assert e.reason == "has ext4 signature"


def test_wipefs_signature_refused():
    e = classified(signatures={"sdd": "gpt"})["sdd"]
    assert e.ok is False
    assert e.reason == "has gpt signature"


def test_member_refused():
    e = classified(md_members={"sdf": "md0"})["sdf"]
    assert e.ok is False
    assert e.reason == "in array md0"


def test_mounted_partition_refused():
    e = classified()["sdg"]
    assert e.ok is False
    assert e.reason == "mounted at /mnt/usb"


def test_normalize_device_forms():
    resolve = lambda p: "/dev/sdb" if p == "/dev/disk/by-id/ata-X" else p
    for form in ("sdb", "/dev/sdb", "/dev/disk/by-id/ata-X"):
        assert normalize_device(form, resolve=resolve) == "sdb"
