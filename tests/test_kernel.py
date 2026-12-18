from srvctl.collectors.kernel import kernel_mismatch, missing_options, parse_kconfig

CFG = """
CONFIG_MD=y
CONFIG_BLK_DEV_MD=y
# CONFIG_MD_RAID1 is not set
CONFIG_MD_RAID456=m
CONFIG_MD_RAID10=y
"""


def test_parse_kconfig():
    k = parse_kconfig(CFG)
    assert k["CONFIG_MD"] == "y"
    assert k["CONFIG_MD_RAID456"] == "m"
    assert "CONFIG_MD_RAID1" not in k


def test_missing_raid1():
    assert missing_options("raid1", parse_kconfig(CFG)) == ["CONFIG_MD_RAID1"]


def test_module_counts_as_present():
    assert missing_options("raid5", parse_kconfig(CFG)) == []


def test_missing_base_options_listed_first():
    assert missing_options("raid10", parse_kconfig("CONFIG_MD_RAID10=y\n")) == ["CONFIG_MD", "CONFIG_BLK_DEV_MD"]


def test_kernel_mismatch_message():
    msg = kernel_mismatch("6.12.58-gentoo", "/usr/src/linux-6.12.60-gentoo")
    assert msg == "running kernel 6.12.58-gentoo, but /usr/src/linux points to 6.12.60-gentoo (reboot or rebuild?)"


def test_kernel_match_is_none():
    assert kernel_mismatch("6.12.60-gentoo", "/usr/src/linux-6.12.60-gentoo") is None
    assert kernel_mismatch("6.12.60-gentoo-dist", "/usr/src/linux-6.12.60-gentoo-dist") is None
    assert kernel_mismatch("6.12.60-gentoo", "") is None
