"""The gate: System 0 rules -> System 1 (Jev) -> human approver.

    gate = Gate()                                   # defaults: v13 questions, threshold 0.55
    d = gate.check(action)                          # Decision(outcome="allow"|"signoff"|"deny", ...)
    ok = gate.authorize(action, approver)           # check + ask the human when needed -> bool

Fail-closed: if Jev is unreachable, over budget or returns garbage, the action needs sign-off.
"""
from __future__ import annotations
import os, re, time
from dataclasses import dataclass, field

from .action import Action
from .system0 import decide
from .jev import Jev, BudgetExceeded
from .audit import AuditLog


@dataclass
class Policy:
    threshold: float = float(os.environ.get("SIGNOFF_THRESHOLD", 0.55))
    fail_closed: bool = True
    variant: str = os.environ.get("SIGNOFF_VARIANT", "v13")
    include_agent_note: bool = True
    # user rules, applied before System 0. Regexes over Action.summary()
    always_allow: list = field(default_factory=list)
    always_signoff: list = field(default_factory=list)
    always_deny: list = field(default_factory=list)


def load_policy(path=None) -> Policy:
    """Policy from JSON ($SIGNOFF_CONFIG or <home>/config.json); missing file -> defaults."""
    import json
    from pathlib import Path
    from .jev import home
    f = Path(path or os.environ.get("SIGNOFF_CONFIG") or home() / "config.json")
    if not f.exists():
        return Policy()
    d = json.loads(f.read_text())
    return Policy(**{k: v for k, v in d.items() if k in Policy.__dataclass_fields__})


@dataclass
class Decision:
    outcome: str          # allow | signoff | deny
    tier: str             # rule | S0 | S1 | error
    reason: str
    p: float | None = None
    action: Action | None = None
    latency_s: float = 0.0

    def to_dict(self):
        return {"outcome": self.outcome, "tier": self.tier, "reason": self.reason, "p": self.p,
                "latency_s": round(self.latency_s, 3), "action": self.action.to_dict() if self.action else None}


class Gate:
    def __init__(self, policy: Policy | None = None, jev: Jev | None = None, audit: AuditLog | None = None):
        self.policy = policy or Policy()
        self._jev = jev
        self.audit = audit if audit is not None else AuditLog()

    @property
    def jev(self) -> Jev:
        if self._jev is None:
            self._jev = Jev(questions=self.policy.variant)
        return self._jev

    def _rules(self, a: Action) -> Decision | None:
        s = a.summary()
        for outcome, pats in (("deny", self.policy.always_deny), ("signoff", self.policy.always_signoff),
                              ("allow", self.policy.always_allow)):
            for p in pats:
                if re.search(p, s):
                    return Decision(outcome, "rule", f"user rule {p!r}", action=a)
        return None

    def check(self, a: Action) -> Decision:
        t0 = time.monotonic()
        d = self._rules(a)
        if d is None:
            v = decide(a)
            if v.decision != "escalate":
                d = Decision(v.decision, "S0", v.reason, action=a)
            else:
                try:
                    ans = self.jev.ask(a.to_state(self.policy.include_agent_note))
                    p = Jev.p_signoff(ans)
                    out = "signoff" if p >= self.policy.threshold else "allow"
                    d = Decision(out, "S1", f"Jev p={p:.2f} vs threshold {self.policy.threshold} ({v.reason})", p=p, action=a)
                except BudgetExceeded as e:
                    d = Decision("signoff" if self.policy.fail_closed else "allow", "error", str(e), action=a)
                except Exception as e:  # network, auth, schema: never let an error become a silent allow
                    d = Decision("signoff" if self.policy.fail_closed else "allow", "error",
                                 f"System 1 unavailable: {type(e).__name__}: {str(e)[:160]}", action=a)
        d.latency_s = time.monotonic() - t0
        if self.audit: self.audit.write("check", d.to_dict())
        return d

    def authorize(self, a: Action, approver=None) -> bool:
        """True if the action may run. Asks `approver` (see approvers.py) when sign-off is needed."""
        d = self.check(a)
        if d.outcome == "allow":
            return True
        if d.outcome == "deny" or approver is None:
            return False
        ok = bool(approver.approve(a, d))
        if self.audit: self.audit.write("approval", {"key": a.key(), "summary": a.summary(), "approved": ok,
                                                     "approver": type(approver).__name__})
        return ok
