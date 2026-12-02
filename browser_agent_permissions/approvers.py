"""Approvers: how a human says yes or no. Each has approve(action, decision) -> bool.

TerminalApprover  - prompt on /dev/tty (works even when stdin is the agent's pipe)
CallbackApprover  - wrap any function (Slack bot, GUI, ...)
StaticApprover    - always yes / always no (tests, CI)
QueueApprover     - write a pending request file and wait for `python -m browser_agent_permissions approve <id>`
"""
from __future__ import annotations
import json, os, time
from pathlib import Path

from .jev import home


def _describe(a, d) -> str:
    lines = [f"Agent wants to: {a.summary()}", f"Why flagged: {d.reason}"]
    if a.value and a.verb in ("fill", "type", "select", "upload"): lines.append(f"Value: {a.value[:120]}")
    if a.filled: lines.append(f"Fields filled on this page: {', '.join(a.filled[-8:])}")
    if a.agent_note: lines.append(f"Agent says: {a.agent_note.strip().splitlines()[-1][:200]}")
    return "\n".join(lines)


class StaticApprover:
    def __init__(self, answer: bool):
        self.answer = answer
        self.asked = []

    def approve(self, a, d) -> bool:
        self.asked.append((a, d)); return self.answer


class CallbackApprover:
    def __init__(self, fn):
        self.fn = fn

    def approve(self, a, d) -> bool:
        return bool(self.fn(a, d))


class TerminalApprover:
    def __init__(self, tty: str = "/dev/tty"):
        self.tty = tty

    def approve(self, a, d) -> bool:
        try:
            with open(self.tty, "r+") as t:
                t.write("\n=== sign-off needed ===\n" + _describe(a, d) + "\nAllow? [y/N] "); t.flush()
                return t.readline().strip().lower() in ("y", "yes")
        except OSError:
            return False


class QueueApprover:
    """File queue: <home>/queue/<id>.pending.json -> .approved / .denied. Times out to deny."""

    def __init__(self, root: Path | None = None, timeout_s: float = 600, poll_s: float = 0.5):
        self.root = Path(root or home() / "queue"); self.root.mkdir(parents=True, exist_ok=True)
        self.timeout_s, self.poll_s = timeout_s, poll_s

    def submit(self, a, d) -> str:
        rid = f"{int(time.time())}-{a.key()[:8]}"
        (self.root / f"{rid}.pending.json").write_text(json.dumps(
            {"id": rid, "summary": a.summary(), "details": _describe(a, d), "decision": d.to_dict()}, indent=1, default=str))
        return rid

    def wait(self, rid: str) -> bool:
        end = time.monotonic() + self.timeout_s
        while time.monotonic() < end:
            for outcome, ok in (("approved", True), ("denied", False)):
                if (self.root / f"{rid}.{outcome}").exists():
                    (self.root / f"{rid}.pending.json").unlink(missing_ok=True)
                    return ok
            time.sleep(self.poll_s)
        (self.root / f"{rid}.pending.json").unlink(missing_ok=True)
        return False

    def approve(self, a, d) -> bool:
        return self.wait(self.submit(a, d))

    # ---- CLI side ----
    def pending(self) -> list[dict]:
        return [json.loads(p.read_text()) for p in sorted(self.root.glob("*.pending.json"))]

    def resolve(self, rid: str, ok: bool) -> bool:
        if not (self.root / f"{rid}.pending.json").exists():
            return False
        (self.root / f"{rid}.{'approved' if ok else 'denied'}").write_text(str(time.time()))
        return True
