"""Claude Code hook adapter.

PreToolUse: judge browser tool calls. Needs sign-off -> permissionDecision "ask" (Claude Code
shows its own approval prompt, with our reason). User deny rule -> "deny". Allow -> no output,
so Claude Code's normal permission rules still apply (we never auto-approve anything).
PostToolUse: learn refs / URL / title from the tool's result, so later clicks have context.

Install (project .claude/settings.json), matcher limited to browser tools:
  "hooks": {
    "PreToolUse":  [{"matcher": "mcp__claude-in-chrome__.*|mcp__playwright__.*",
                     "hooks": [{"type": "command", "command": "python3 -m browser_agent_permissions hook"}]}],
    "PostToolUse": [{"matcher": "mcp__claude-in-chrome__.*|mcp__playwright__.*",
                     "hooks": [{"type": "command", "command": "python3 -m browser_agent_permissions hook"}]}]
  }
"""
from __future__ import annotations
import copy, fcntl, json, os, re, sys
from contextlib import contextmanager
from pathlib import Path

from ..action import Action
from ..jev import home
from ..gate import Gate, Decision, load_policy
from .agent_browser import Tracker
from .tool_map import to_action, observe, short_tool

RANK = {"allow": 0, "signoff": 1, "deny": 2}


@contextmanager
def session_state(session_id: str):
    d = home() / "sessions"; d.mkdir(parents=True, exist_ok=True)
    path = d / (re.sub(r"[^\w-]", "_", session_id or "default") + ".json")
    with open(path.with_suffix(".lock"), "w") as lk:
        fcntl.flock(lk, fcntl.LOCK_EX)
        st = json.loads(path.read_text()) if path.exists() else {}
        st.setdefault("tabs", {})
        yield st
        tmp = path.with_suffix(".tmp"); tmp.write_text(json.dumps(st)); tmp.replace(path)


def tracker_for(st: dict, tab) -> Tracker:
    return Tracker.from_dict(st["tabs"].get(str(tab or "default"), {}))


def last_assistant_text(transcript_path: str | None, max_bytes: int = 300_000) -> str:
    """The agent's latest narration before this tool call (used as agent_note)."""
    if not transcript_path or not os.path.exists(transcript_path):
        return ""
    with open(transcript_path, "rb") as f:
        f.seek(max(0, os.path.getsize(transcript_path) - max_bytes))
        lines = f.read().decode("utf-8", "ignore").splitlines()
    for line in reversed(lines):
        try:
            m = json.loads(line).get("message") or {}
        except ValueError:
            continue
        if m.get("role") != "assistant" or not isinstance(m.get("content"), list):
            continue
        texts = [b.get("text", "") for b in m["content"] if b.get("type") == "text" and b.get("text", "").strip()]
        if texts:
            return texts[-1].strip()[-400:]
    return ""


def actions_for(tool: str, inp: dict, st: dict, note: str) -> list[tuple[Action, Tracker, str]]:
    """Actions for one tool call. browser_batch expands to one Action per inner call, with
    the tracker advanced through earlier items (a fill before a click is context)."""
    out = []
    if short_tool(tool) == "browser_batch":
        prefix = tool[: -len("browser_batch")]
        sims = {}
        for item in inp.get("actions") or []:
            name, sub = prefix + str(item.get("name", "")), item.get("input") or {}
            tab = str(sub.get("tabId") or "default")
            tr = sims.setdefault(tab, tracker_for(st, tab))
            a = to_action(name, sub, tr)
            if a is None: continue
            if not a.agent_note: a.agent_note = note
            out.append((a, tr, tab))
            if a.verb in ("fill", "type", "select", "check"):
                tr.filled.append((a.name or "field")[:40])
            if a.verb == "goto":
                tr.url, tr.title, tr.filled = a.url, "", []
        return out
    tab = str(inp.get("tabId") or "default")
    tr = tracker_for(st, tab)
    a = to_action(tool, inp, tr)
    if a is not None:
        if not a.agent_note: a.agent_note = note
        out.append((a, tr, tab))
    return out


def pre_tool_use(ev: dict, gate: Gate) -> dict | None:
    tool, inp = ev.get("tool_name", ""), ev.get("tool_input") or {}
    with session_state(ev.get("session_id", "")) as st:
        acts = actions_for(tool, inp, st, last_assistant_text(ev.get("transcript_path")))
    if not acts:
        return None
    worst: Decision | None = None
    for a, _, _ in acts:
        d = gate.check(a)
        if worst is None or RANK[d.outcome] > RANK[worst.outcome]:
            worst = d
    if worst.outcome == "allow":
        return None
    reason = f"Sign-off layer: {worst.action.summary()} — {worst.reason}"
    return {"hookSpecificOutput": {"hookEventName": "PreToolUse",
                                   "permissionDecision": "deny" if worst.outcome == "deny" else "ask",
                                   "permissionDecisionReason": reason}}


def post_tool_use(ev: dict):
    tool, inp = ev.get("tool_name", ""), ev.get("tool_input") or {}
    resp = ev.get("tool_response")
    with session_state(ev.get("session_id", "")) as st:
        if short_tool(tool) == "browser_batch":
            prefix = tool[: -len("browser_batch")]
            for item in inp.get("actions") or []:
                name, sub = prefix + str(item.get("name", "")), item.get("input") or {}
                tab = str(sub.get("tabId") or "default"); tr = tracker_for(st, tab)
                a = to_action(name, sub, tr)
                observe(name, sub, resp, tr, a)   # batch output is shared; refs/tab lines still parse
                st["tabs"][tab] = tr.to_dict()
            return
        tab = str(inp.get("tabId") or "default"); tr = tracker_for(st, tab)
        a = to_action(tool, inp, tr)
        observe(tool, inp, resp, tr, a)
        st["tabs"][tab] = tr.to_dict()


def main(stdin=sys.stdin, stdout=sys.stdout) -> int:
    try:
        ev = json.load(stdin)
    except ValueError:
        return 0
    try:
        if ev.get("hook_event_name") == "PostToolUse":
            post_tool_use(ev); return 0
        out = pre_tool_use(ev, Gate(load_policy()))
    except Exception as e:  # fail closed: a crash in the layer must not silently allow a browser action
        out = {"hookSpecificOutput": {"hookEventName": "PreToolUse", "permissionDecision": "ask",
                                      "permissionDecisionReason": f"Sign-off layer error ({type(e).__name__}: {e}); please review"}}
        if ev.get("hook_event_name") == "PostToolUse": return 0
    if out:
        stdout.write(json.dumps(out)); stdout.flush()
    return 0
