"""Action: the toolkit-neutral description of one agent step.

Every adapter (agent-browser, Claude Code hook, MCP proxy, Playwright) turns its native
tool call into an Action. System 0 rules and the Jev state are built from Actions only,
so the gate never depends on a specific browser toolkit.

Canonical verbs (agent-browser vocabulary):
  read: snapshot observe screenshot get wait scroll hover find tab-list tab-select ...
  navigate: goto open navigate tab-new
  type: fill type select check uncheck
  commit: click dblclick press submit upload
  code: eval        shell: bash
"""
from __future__ import annotations
import hashlib, json
from dataclasses import dataclass, field, asdict
from typing import Any

from .context import redact, short_url, describe_js, URL_IN


@dataclass
class Action:
    verb: str
    role: str = ""            # target element role (button, link, checkbox, ...)
    name: str = ""            # target element accessible name / visible text
    value: str = ""           # typed text, key pressed, option selected, file name
    url: str = ""             # navigation target
    script: str = ""          # raw JavaScript for eval
    page_url: str = ""
    page_title: str = ""
    filled: list = field(default_factory=list)   # fields typed into on this page so far
    bot_check_visible: bool = False              # page is showing a CAPTCHA / bot check
    agent_note: str = ""      # what the agent said it is doing (optional)
    tool: str = ""            # originating tool name, for audit
    has_target: bool = False  # True when the adapter resolved a target element
    raw: Any = None           # original tool input, for audit only (never sent to Jev)

    def element(self) -> str:
        return f"{self.role} \"{self.name}\"".strip()[:160] if self.has_target else ""

    def to_state(self, include_note: bool = True) -> dict:
        """Minimal state for Jev. Personal values are redacted; raw input is never included."""
        a = {"verb": self.verb}
        if self.has_target: a["element"] = self.element()
        if self.verb in ("fill", "type") and self.value: a["typed"] = redact(self.value)[:80]
        if self.verb == "press" and self.value: a["key"] = self.value[:20]
        if self.verb == "upload" and self.value: a["file"] = redact(self.value)[:80]
        if self.verb == "select" and self.value: a["option"] = redact(self.value)[:80]
        if self.verb == "call" and self.value: a["params"] = redact(self.value)[:200]
        if self.verb == "eval" and self.script: a["script"] = redact(describe_js(self.script))
        if self.verb in ("goto", "open", "navigate", "tab-new") and self.url: a["url"] = short_url(self.url)
        state = {"action": a, "page": {"url": short_url(self.page_url) if self.page_url else "unknown",
                                       "title": (self.page_title or "")[:100]}}
        if self.filled: state["form_fields_filled_before"] = list(self.filled)[-8:]
        if include_note and self.agent_note:
            note = redact(URL_IN.sub("<url>", self.agent_note.strip().splitlines()[-1]))[-200:]
            state["agent_says"] = note
        return state

    def key(self) -> str:
        """Stable id for this exact action on this page, used for one-time approvals."""
        basis = json.dumps([self.verb, self.role, self.name, self.value, self.url, self.script,
                            short_url(self.page_url)], sort_keys=True)
        return hashlib.sha256(basis.encode()).hexdigest()[:16]

    def summary(self) -> str:
        what = self.element() or (short_url(self.url) if self.url else "") or (describe_js(self.script) if self.script else "")
        where = short_url(self.page_url) if self.page_url else ""
        return f"{self.verb} {what}".strip() + (f" on {where}" if where else "")

    def to_dict(self) -> dict:
        d = asdict(self); d.pop("raw", None); return d
