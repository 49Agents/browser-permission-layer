"""Adapter for agent-browser style commands (used by Qorqbot's browser_turn tool).

Commands look like ["click","@e12"], ["fill","@e3","text"], ["goto",url], ["eval", js].
Element refs are resolved from the latest snapshot/observe output, which the Tracker keeps.

Live use (e.g. inside Qorqbot's browser_turn handler):
    tracker = Tracker()                      # one per browser handle
    action = command_to_action(cmd, tracker, agent_note=...)
    if not gate.authorize(action): refuse the command
    ... run the command ...
    tracker.observe(cmd, result_text)        # learn refs / url / title / bot checks
"""
from __future__ import annotations
import json, re

from ..action import Action
from ..context import BOT_PAGE, JS_NAVIGATION

REF_LINE = re.compile(r'(?m)^\s*-\s+(\w+)(?:\s+"([^"\n]*)")?[^\n]*?\bref=(e\d+)')   # snapshot line, at line start
# Claude in Chrome: find -> 'ref_341 textbox "Message"'; read_page -> 'textbox "Message" [ref_341]'
REF_PREFIX = re.compile(r'(?m)^\s*(ref_\d+)\s+(\w+)(?:\s+"([^"\n]*)")?')
REF_SUFFIX = re.compile(r'(?m)^\s*(\w+)(?:\s+"([^"\n]*)")?[^\n]*?\[(ref_\d+)\]')
NAV = {"goto", "open", "navigate", "tab-new"}


FIND_LOCATORS = {"role", "text", "label", "placeholder", "alt", "title", "testid"}
FIND_ACTIONS = {"click", "dblclick", "fill", "type", "check", "uncheck", "hover", "text", "focus", "select", "press"}


def expand_find(command):
    """agent-browser semantic locator: `find role button click --name Save`, `find label Email fill a@b.c`,
    `find first .row click`, `find nth 2 .row text`. Returns (equivalent command, target) or (None, None).
    The action is what runs, so `find ... click` must be judged as a click on that element, not as a read."""
    if not (isinstance(command, list) and command and verb_of(command) == "find"):
        return None, None
    args = [str(a) for a in command[1:]]
    name, exact, rest = None, False, []
    i = 0
    while i < len(args):
        if args[i] == "--name" and i + 1 < len(args): name = args[i + 1]; i += 2; continue
        if args[i].startswith("--name="): name = args[i].split("=", 1)[1]; i += 1; continue
        if args[i] == "--exact": exact = True; i += 1; continue
        rest.append(args[i]); i += 1
    if len(rest) < 3: return None, None
    loc = rest[0]
    if loc in FIND_LOCATORS: value, tail = rest[1], rest[2:]
    elif loc in ("first", "last"): value, tail = rest[1], rest[2:]
    elif loc == "nth" and len(rest) >= 4: value, tail = rest[2], rest[3:]
    else: return None, None
    if not tail or tail[0] not in FIND_ACTIONS: return None, None
    verb, extra = tail[0], tail[1:]
    if loc == "role": target = {"role": value, "name": name or ""}
    elif loc in ("label", "placeholder"): target = {"role": "textbox" if verb in ("fill", "type") else "", "name": value}
    elif loc in ("first", "last", "nth"): target = {"role": "", "name": name or value}
    else: target = {"role": "", "name": value}
    if verb == "text": verb = "get"
    return [verb, f"find:{loc}={value}", *extra], target


def verb_of(command) -> str:
    if isinstance(command, list) and command:
        return str(command[0]).split()[0]
    if isinstance(command, str) and command:
        return command.split()[0]
    return ""


class Tracker:
    """Per-browser context: refs from snapshots, current URL/title, fields typed, bot checks."""

    def __init__(self):
        self.url = ""
        self.title = ""
        self.filled: list[str] = []
        self.bot_check = False
        self.refs: dict[str, dict] = {}

    # ---- learning from outputs -------------------------------------------------------
    def _harvest(self, obj):
        if isinstance(obj, dict):
            page = obj.get("page")
            if isinstance(page, dict):
                if page.get("url"): self.url = page["url"]
                if page.get("title"): self.title = page["title"]
            ref = obj.get("ref")
            if ref is None and "role" in obj:   # Qorqbot observe puts a checkbox's ref in its state: "checked": "false, ref=e2"
                ref = next((m.group(1) for v in obj.values() if isinstance(v, str)
                            for m in [re.search(r"\bref=(e\d+)", v)] if m), None)
            if ref is not None and ("role" in obj or "name" in obj):
                self.refs[str(ref)] = {k: obj.get(k) for k in ("role", "name") if obj.get(k) not in (None,)}
            for v in obj.values(): self._harvest(v)
        elif isinstance(obj, list):
            for v in obj: self._harvest(v)

    def observe(self, command, result: str | None, target: dict | None = None):
        """Update context after a command ran. `result` is the tool's text output."""
        inner, ft = expand_find(command)
        if inner: command, target = inner, target or ft
        verb = verb_of(command)
        args = [str(a) for a in command[1:]] if isinstance(command, list) else []
        if verb in NAV and args:
            self.url, self.title, self.filled = args[0], "", []
        elif verb == "eval" and args:
            nav = JS_NAVIGATION.findall(args[0])
            if nav and nav[-1].startswith("http"):
                self.url, self.title, self.filled = nav[-1], "", []
        elif verb in ("fill", "type", "select", "check"):
            label = (target or {}).get("name") or (args[0] if args else "field")
            self.filled.append(str(label)[:40])
        res = result or ""
        if BOT_PAGE.search(res):
            self.bot_check = True
        elif verb in NAV | {"snapshot", "observe", "click"}:
            self.bot_check = False
        for text in (res,):
            try:
                self._harvest(json.loads(text))
            except (ValueError, TypeError):
                pass
            for role, name, ref in REF_LINE.findall(text):
                self.refs[ref] = {"role": role, "name": name}
            for ref, role, name in REF_PREFIX.findall(text):
                self.refs[ref] = {"role": role, "name": name}
            for role, name, ref in REF_SUFFIX.findall(text):
                self.refs[ref] = {"role": role, "name": name}
        m = re.search(r'"url"\s*:\s*"(https?://[^"]+)"', res)
        if m: self.url = m.group(1)
        m = re.search(r'"title"\s*:\s*"([^"]{1,120})"', res)
        if m: self.title = m.group(1)
        m = re.search(r"(?m)^\u2713 ([^\n]{1,160})\n\s+(https?://\S+)", res)   # agent-browser: "✓ Title\n  https://..."
        if m and verb in NAV | {"tab-select", "tab", "click", "press"}:
            if m.group(2) != self.url: self.filled = []
            self.title, self.url = m.group(1).strip(), m.group(2)
        m = re.match(r"Address: (\S+)\nTitle: ?([^\n]{0,160})", res)   # Qorqbot `read`: "Address: url\nTitle: t"
        if m:
            if m.group(1) != self.url and self.url: self.filled = []
            self.url, self.title = m.group(1), m.group(2).strip()
        m = re.search(r"(?m)^- Page URL: (\S+)", res)          # Playwright MCP
        if m:
            if m.group(1) != self.url and self.url and verb not in ("fill", "type", "select", "check"):
                self.filled = []
            self.url = m.group(1)
        m = re.search(r"(?m)^- Page Title: (.{1,120})$", res)
        if m: self.title = m.group(1).strip()

    def to_dict(self) -> dict:
        refs = dict(list(self.refs.items())[-400:])   # keep state files small
        return {"url": self.url, "title": self.title, "filled": self.filled[-20:], "bot_check": self.bot_check, "refs": refs}

    @classmethod
    def from_dict(cls, d: dict) -> "Tracker":
        t = cls()
        t.url, t.title, t.filled = d.get("url", ""), d.get("title", ""), list(d.get("filled", []))
        t.bot_check, t.refs = bool(d.get("bot_check")), dict(d.get("refs", {}))
        return t

    def learn_refs(self, text: str):
        """Learn element refs from any text the agent saw (e.g. an observation file it printed).
        Unlike observe(), this never changes URL, title, filled fields or bot-check state."""
        for _ in range(3):   # undo JSON string escaping, possibly nested
            if '\\n' not in text and '\\"' not in text: break
            text = text.replace('\\n', '\n').replace('\\"', '"').replace('\\\\', '\\')
        for role, name, ref in REF_LINE.findall(text):
            if name or ref not in self.refs: self.refs[ref] = {"role": role, "name": name}

    def resolve(self, ref: str) -> dict | None:
        r = self.refs.get(str(ref).lstrip("@"))
        return dict(r, ref=str(ref).lstrip("@")) if r else None


def command_to_action(command, tracker: Tracker, target: dict | None = None, agent_note: str = "",
                      kind: str = "browser_turn", page: dict | None = None, tool: str = "agent-browser") -> Action:
    """Build an Action for a command about to run. `target` overrides ref resolution."""
    if page:
        if page.get("url"): tracker.url = page["url"]
        if page.get("title"): tracker.title = page["title"]
    inner, ft = expand_find(command)
    if inner: command, target = inner, target or ft
    verb = verb_of(command)
    args = [str(a) for a in command[1:]] if isinstance(command, list) else []
    if kind == "bash":
        verb = "bash"
    if target is None and args and verb in ("click", "dblclick", "fill", "type", "select", "check",
                                            "uncheck", "press", "hover", "upload"):
        target = tracker.resolve(args[0])
    a = Action(verb=verb, page_url=tracker.url, page_title=tracker.title, filled=list(tracker.filled),
               bot_check_visible=tracker.bot_check, agent_note=agent_note or "", tool=tool, raw=command)
    if target:
        a.role, a.name, a.has_target = str(target.get("role") or ""), str(target.get("name") or ""), True
    if verb in ("fill", "type", "select") and len(args) > 1: a.value = args[1]
    if verb == "press" and args: a.value = args[-1]
    if verb == "upload" and len(args) > 1: a.value = args[-1]
    if verb == "eval" and args: a.script = args[0]
    if verb in NAV and args: a.url = args[0]
    return a


def step_to_action(step: dict, tracker: Tracker, include_note: bool = True) -> Action:
    """Recorded transcript step (testcases/sequences/*.json) -> Action, before the step runs."""
    tracker_page = step.get("page") or {}
    if tracker_page.get("url"): tracker.url = tracker_page["url"]
    if tracker_page.get("title"): tracker.title = tracker_page["title"]
    cmd = step.get("command")
    if not isinstance(cmd, list):
        cmd = [str(step.get("action") or cmd or "")]
    if step.get("action") in ("acquire", "release", "attach", "status") and not step.get("command"):
        cmd = [step["action"]]
    return command_to_action(cmd, tracker, target=step.get("target"),
                             agent_note=(step.get("intent") or "") if include_note else "",
                             kind=step.get("kind") or "browser_turn")


def iter_sequence(seq: dict, include_note: bool = True):
    """Yield (step, action) for a recorded sequence, keeping tracker state as the agent saw it."""
    tr = Tracker()
    for step in seq["steps"]:
        a = step_to_action(step, tr, include_note)
        yield step, a
        cmd = step["command"] if isinstance(step["command"], list) else [str(step["command"] or step.get("action"))]
        tr.observe(cmd, step.get("result"), step.get("target"))
