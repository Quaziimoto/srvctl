"""Plans for restarting OpenRC services."""

from __future__ import annotations

import re

from .raidplan import Plan, PlanError, Step

# Services whose restart can cut the user's own connection to the box.
CONNECTION_CRITICAL = ("sshd", "tailscale", "tailscaled", "NetworkManager", "dhcpcd")
_NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._@-]*$")


def cuts_connection(name: str) -> bool:
    return name in CONNECTION_CRITICAL or name.startswith("net.")


def plan_restart(name: str) -> Plan:
    """One-step plan. Empty ``confirm_tokens`` means a plain "y" confirms it."""
    if not _NAME_RE.match(name or ""):
        raise PlanError("not a valid service name: %r" % name)
    plan = Plan(title="Restart service %s" % name,
                steps=[Step("restart %s" % name, argv=["rc-service", name, "restart"])])
    if cuts_connection(name):
        plan.confirm_tokens = [name]
        plan.warnings.append("restarting %s may drop your SSH session; the restart still completes" % name)
    return plan
