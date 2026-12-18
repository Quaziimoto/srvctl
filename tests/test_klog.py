import os

from srvctl.collectors.klog import group_by_device, parse_dmesg

FIX = os.path.join(os.path.dirname(__file__), "fixtures")


def errors():
    with open(os.path.join(FIX, "dmesg_errors.txt")) as fh:
        return parse_dmesg(fh.read())


def test_dmesg_only_disk_errors():
    assert len(errors()) == 5
    first = errors()[0]
    assert first.device == "sdc"
    assert first.when == "2026-12-18T09:10:11"
    assert first.message.startswith("blk_update_request: I/O error")


def test_dmesg_groups_by_device():
    groups = group_by_device(errors())
    assert len(groups["sdc"]) == 3
    assert len(groups["sdb"]) == 1
    assert len(groups["ata3"]) == 1


def test_partition_maps_to_disk():
    assert errors()[2].device == "sdb"
