import os

from srvctl.collectors.openrc import bad_services, parse_rc_status

FIX = os.path.join(os.path.dirname(__file__), "fixtures")


def entries():
    with open(os.path.join(FIX, "rc_status_all.txt")) as fh:
        return parse_rc_status(fh.read())


def test_rc_status_parses_runlevels():
    e = {s.name: s for s in entries()}
    assert e["sshd"].runlevel == "default"
    assert e["sshd"].state == "crashed"
    assert e["cronie"].state == "started"
    assert e["net.eth1"].runlevel == "hotplugged"


def test_rc_status_crashed():
    names = [s.name for s in bad_services(entries())]
    assert names == ["sshd", "nginx"]
