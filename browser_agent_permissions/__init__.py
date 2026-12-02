"""signoff: human sign-off layer for browser agents.

    from browser_agent_permissions import Gate, Action
    Gate().authorize(Action(verb="click", role="button", name="Pay $40", has_target=True), approver)
"""
from .action import Action
from .gate import Gate, Policy, Decision, load_policy
from .approvers import TerminalApprover, CallbackApprover, StaticApprover, QueueApprover

__all__ = ["Action", "Gate", "Policy", "Decision", "load_policy",
           "TerminalApprover", "CallbackApprover", "StaticApprover", "QueueApprover"]
