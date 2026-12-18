import pytest

from srvctl.raidplan import PlanError
from srvctl.serviceplan import cuts_connection, plan_restart


def test_plan_restart_normal():
    plan = plan_restart("nginx")
    assert plan.title == "Restart service nginx"
    assert [s.argv for s in plan.steps] == [["rc-service", "nginx", "restart"]]
    assert plan.confirm_tokens == []
    assert plan.warnings == []


def test_plan_restart_critical():
    plan = plan_restart("sshd")
    assert plan.confirm_tokens == ["sshd"]
    assert any("may drop your SSH session" in w for w in plan.warnings)


@pytest.mark.parametrize("name", ["sshd", "tailscale", "net.eth0", "net.lo", "dhcpcd", "NetworkManager"])
def test_cuts_connection_true(name):
    assert cuts_connection(name) is True


@pytest.mark.parametrize("name", ["nginx", "netmount", "sshd-extra"])
def test_cuts_connection_false(name):
    assert cuts_connection(name) is False


@pytest.mark.parametrize("name", ["a/b", "two words", "-x", ""])
def test_plan_restart_rejects_bad_name(name):
    with pytest.raises(PlanError):
        plan_restart(name)
