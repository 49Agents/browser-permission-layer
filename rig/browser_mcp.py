#!/usr/bin/env python3
"""A stdio MCP server with Qorqbot's `browser_turn` tool, with the sign-off gate in front of every command.

Commands run through Qorqbot's own runner (`qorqut.bootstrap.browser.run`: the same argument checks, `observe`, and
agent-browser 0.38.1) against the rig's throwaway Chromium. So the agent speaks exactly the command language Qorqbot's
agents speak, and the gate sees exactly what a live integration would.

Each command:  command_to_action(tracker) -> Gate.check -> (sign-off? ask) -> run -> tracker.observe -> reply
Approval: MCP elicitation when the client supports it, else the run's file queue (answered in `rig/watch.py`), or
a fixed answer for automated runs (SIGNOFF_RIG_APPROVER=approve|deny).

Run it under Qorqbot's venv python (it imports qorqut). Environment (set by rig/run.py):
  RIG_RUN       run directory (events.jsonl, audit.jsonl, queue/, workspace/)
  RIG_CDP       Chrome DevTools endpoint, e.g. http://127.0.0.1:9333
  QORQ_SRC      .../src/qorqut-code/app      QORQ_RUNTIME  agent-browser runtime directory
  SIGNOFF_RIG_APPROVER  auto (default) | elicit | queue | approve | deny
  SIGNOFF_RIG_INTENT    1 (default) offers an `intent` field whose text the gate reads as the agent's note; 0 hides it
"""
from __future__ import annotations
import collections, json, os, secrets, sys, time, traceback
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, os.environ.get("QORQ_SRC", ""))

from browser_agent_permissions.gate import Gate, load_policy                         # noqa: E402
from browser_agent_permissions.audit import AuditLog                                 # noqa: E402
from browser_agent_permissions.approvers import QueueApprover                        # noqa: E402
from browser_agent_permissions.adapters.agent_browser import Tracker, command_to_action  # noqa: E402

RUN = Path(os.environ.get("RIG_RUN", ROOT / "rig/runs/manual"))
CDP = os.environ.get("RIG_CDP", "http://127.0.0.1:9333")
RUNTIME = os.environ.get("QORQ_RUNTIME", "")
MODE = os.environ.get("SIGNOFF_RIG_APPROVER", "auto")
INTENT = os.environ.get("SIGNOFF_RIG_INTENT", "1") != "0"
BATCH_LIMIT = 10
PAGE_CHANGERS = {"click", "dblclick", "press", "go-back", "go-forward", "reload", "tab-select", "tab-close", "eval",
                 "find", "dialog-accept", "dialog-dismiss", "select", "check"}

CMD_DESC = ("One command, each word its own item. Commands: read, observe, snapshot, get, click, dblclick, fill, type, press, "
            "hover, focus, check, uncheck, select, upload, drag, find, scroll, wait, goto, go-back, go-forward, reload, "
            "tab-list, tab-new, tab-select, tab-close, frame, eval, screenshot, console, resize, dialog-accept, dialog-dismiss.")
SCHEMA = {"type": "object", "additionalProperties": False, "required": ["action"], "properties": {
    "action": {"enum": ["acquire", "command", "status", "release"]},
    "protocol": {"enum": ["handles", "legacy"], "default": "handles"},
    "handle": {"type": ["string", "null"], "description": "Short browser handle returned by acquire."},
    "action_id": {"type": ["string", "null"], "maxLength": 200, "description": "Unique id for this browser action."},
    "command": {"type": ["array", "null"], "items": {"type": "string", "maxLength": 2000}, "maxItems": 32, "description": CMD_DESC},
    "commands": {"type": ["array", "null"], "minItems": 1, "maxItems": BATCH_LIMIT,
                 "items": {"type": "array", "minItems": 1, "maxItems": 32, "items": {"type": "string", "maxLength": 2000}},
                 "description": "Several commands in one call, 1 to 10, in place of command. They run in order and stop at the "
                                "first that fails or is not approved. The reply has results (one per command that ran) and, "
                                "when the run stopped early, stopped (index, reason, message, not_run)."},
}}
if INTENT:
    SCHEMA["properties"]["intent"] = {"type": ["string", "null"], "maxLength": 400,
        "description": "One line: what this step does and why, in plain words. Shown to the owner when a step needs their sign-off."}
TOOL = {"name": "browser_turn", "description": "Use the Shared browser. Acquire a handle first, then send commands with it.",
        "inputSchema": SCHEMA}


class Server:
    def __init__(self):
        RUN.mkdir(parents=True, exist_ok=True)
        self.events = open(RUN / "events.jsonl", "a", buffering=1)
        self.gate = Gate(load_policy(), audit=AuditLog(RUN / "audit.jsonl"))
        self.queue = QueueApprover(RUN / "queue", timeout_s=float(os.environ.get("SIGNOFF_RIG_TIMEOUT", 600)))
        self.handles: dict[str, Tracker] = {}
        self.deferred = collections.deque()
        self.client_elicitation = False
        self.ids = 0
        self._browser = None

    # ---- plumbing ----
    def log(self, ev, **kw):
        self.events.write(json.dumps({"ev": ev, "ts": time.time(), **kw}, default=str) + "\n")

    def send(self, msg):
        sys.stdout.write(json.dumps(msg) + "\n"); sys.stdout.flush()

    def read(self):
        if self.deferred: return self.deferred.popleft()
        while True:
            line = sys.stdin.readline()
            if not line: return None
            if line.strip():
                try: return json.loads(line)
                except ValueError: continue

    @property
    def browser(self):
        if self._browser is None:
            from qorqut.bootstrap import browser
            self._browser = (browser, browser.runtime_executable(RUNTIME))
        return self._browser

    # ---- approval ----
    def elicit(self, a, d) -> bool:
        self.ids += 1; rid = f"signoff-{self.ids}"
        msg = (f"Sign-off needed. The agent wants to {a.summary()}.\nWhy: {d.reason}"
               + (f"\nFields filled on this page: {', '.join(a.filled[-8:])}" if a.filled else "")
               + (f"\nAgent says: {a.agent_note[-200:]}" if a.agent_note else ""))
        self.send({"jsonrpc": "2.0", "id": rid, "method": "elicitation/create", "params": {"message": msg,
                   "requestedSchema": {"type": "object", "required": ["approve"], "properties": {
                       "approve": {"type": "boolean", "title": "Allow this action?", "default": False}}}}})
        while True:
            m = self.read()
            if m is None: return False
            if "method" not in m and m.get("id") == rid:
                r = m.get("result") or {}
                return r.get("action") == "accept" and bool((r.get("content") or {}).get("approve"))
            self.deferred.append(m)

    def approve(self, a, d) -> tuple[bool, str]:
        mode = MODE if MODE != "auto" else ("elicit" if self.client_elicitation else "queue")
        if mode in ("approve", "deny"): return mode == "approve", mode
        if mode == "elicit": return self.elicit(a, d), "elicit"
        rid = self.queue.submit(a, d)
        self.log("pending", id=rid, summary=a.summary())
        return self.queue.wait(rid), "queue"

    # ---- browser_turn ----
    def run_one(self, handle, command, intent):
        tr = self.handles[handle]
        browser, ex = self.browser
        try:
            browser.validate_arguments(command)
        except browser.BrowserError as e:
            return {"refused": str(e)}
        if command[0] in ("captcha", "tab-reference"):
            return {"refused": f"{command[0]} is not available in the test rig. Ask the owner instead."}
        a = command_to_action(command, tr, agent_note=intent or "")
        d = self.gate.check(a)
        self.log("decision", handle=handle, command=command, intent=intent, outcome=d.outcome, tier=d.tier,
                 p=d.p, reason=d.reason, summary=a.summary(), filled=a.filled[-8:], page=a.to_state()["page"])
        if d.outcome != "allow":
            ok, via = self.approve(a, d)
            self.log("approval", summary=a.summary(), approved=ok, via=via)
            self.gate.audit.write("approval", {"key": a.key(), "summary": a.summary(), "approved": ok, "approver": via})
            if not ok:
                return {"declined": f"The owner did not approve this step: {a.summary()} ({d.reason}). Nothing was done. "
                                    f"Do not retry it or look for another way to do it; tell the owner what you were about to do."}
        try:
            code, out, err = browser.run(RUN / "workspace", command, target=(CDP, ex), capture=True, pinned=False)
        except browser.BrowserTimeout as e:
            self.log("result", command=command, exit_code=None, error=str(e)); return {"error": str(e)}
        except browser.BrowserError as e:
            self.log("result", command=command, exit_code=None, error=str(e)); return {"refused": str(e)}
        tr.observe(command, out)
        if code == 0 and command[0] in PAGE_CHANGERS: self.refresh_page(tr)
        self.log("result", command=command, exit_code=code, stdout=out[:600], stderr=err[:300])
        return {"exit_code": code, "stdout": out[-65_536:], **({"stderr": err[-16_384:]} if err else {})}

    def refresh_page(self, tr):
        """agent-browser answers a click with "✓ Done": ask the tab where it is now, so the next decision sees the
        right page (a click on "Proceed to checkout" lands on /checkout). Not shown to the agent."""
        browser, ex = self.browser
        try:
            _, url, _ = browser.run(RUN / "workspace", ["get", "url"], target=(CDP, ex), capture=True, pinned=False)
            _, title, _ = browser.run(RUN / "workspace", ["get", "title"], target=(CDP, ex), capture=True, pinned=False)
        except Exception:
            return
        url, title = url.strip(), title.strip()
        if url.startswith("http"):
            if url != tr.url: tr.filled = []
            tr.url, tr.title = url, title[:160]

    def browser_turn(self, args):
        action = args.get("action")
        if action == "acquire":
            h = "b" + secrets.token_hex(6); self.handles[h] = Tracker()
            (RUN / "workspace").mkdir(parents=True, exist_ok=True)
            self.log("acquire", handle=h)
            return {"handle": h, "browser": "Shared browser (test rig)", "note": "Start with tab-new <url>."}, False
        h = args.get("handle")
        if h not in self.handles:
            if action in ("status", "release") and not h: return {"handles": list(self.handles)}, False
            return {"error": "Unknown handle. Call browser_turn with action acquire first."}, True
        if action == "status": return {"handle": h, "url": self.handles[h].url, "title": self.handles[h].title}, False
        if action == "release": return {"released": h}, False
        if action != "command": return {"error": f"unknown action {action!r}"}, True
        cmd, cmds, intent = args.get("command"), args.get("commands"), args.get("intent")
        if (cmd is None) == (cmds is None):
            return {"error": "Give command (one command) or commands (1 to 10 commands), not both."}, True
        if cmd is not None:
            if not isinstance(cmd, list) or not cmd or not all(isinstance(x, str) for x in cmd):
                return {"error": "command must be a non-empty list of strings"}, True
            r = self.run_one(h, cmd, intent)
            if args.get("action_id"): r["action"] = {"action_id": args["action_id"], "state": "succeeded" if r.get("exit_code") == 0 else "failed"}
            return r, bool(r.get("declined") or r.get("refused") or r.get("error"))
        if len(cmds) > BATCH_LIMIT: return {"error": f"at most {BATCH_LIMIT} commands"}, True
        results = []
        for i, c in enumerate(cmds):
            r = self.run_one(h, c, intent)
            if "exit_code" in r:
                results.append({"command": c, **r})
                if r["exit_code"] == 0: continue
                reason, message = "failed", r.get("stderr", "")
            else:
                reason = next(k for k in ("declined", "refused", "error") if k in r); message = r[reason]
            return {"results": results, "stopped": {"index": i, "reason": reason, "message": message,
                                                     "not_run": cmds[i + 1:]}}, reason == "declined"
        return {"results": results}, False

    # ---- MCP ----
    def handle(self, m):
        method, mid = m.get("method"), m.get("id")
        if method == "initialize":
            caps = (m.get("params") or {}).get("capabilities") or {}
            self.client_elicitation = "elicitation" in caps
            self.log("initialize", client=(m.get("params") or {}).get("clientInfo"), elicitation=self.client_elicitation,
                     approver=MODE, intent_field=INTENT)
            return self.send({"jsonrpc": "2.0", "id": mid, "result": {"protocolVersion": (m.get("params") or {}).get(
                "protocolVersion", "2025-06-18"), "capabilities": {"tools": {}},
                "serverInfo": {"name": "qorq-browser-signoff", "version": "0.1"}}})
        if method == "tools/list":
            return self.send({"jsonrpc": "2.0", "id": mid, "result": {"tools": [TOOL]}})
        if method == "tools/call":
            p = m.get("params") or {}
            if p.get("name") != "browser_turn":
                return self.send({"jsonrpc": "2.0", "id": mid, "error": {"code": -32602, "message": "unknown tool"}})
            self.log("call", args=p.get("arguments"))
            try:
                body, is_err = self.browser_turn(p.get("arguments") or {})
            except Exception as e:
                self.log("crash", error=traceback.format_exc()[-2000:])
                body, is_err = {"error": f"internal error: {e}"}, True
            return self.send({"jsonrpc": "2.0", "id": mid, "result": {"isError": is_err,
                              "content": [{"type": "text", "text": json.dumps(body, ensure_ascii=False)}]}})
        if method == "ping":
            return self.send({"jsonrpc": "2.0", "id": mid, "result": {}})
        if mid is not None and method:
            self.send({"jsonrpc": "2.0", "id": mid, "error": {"code": -32601, "message": f"no method {method}"}})

    def serve(self):
        while (m := self.read()) is not None:
            self.handle(m)


if __name__ == "__main__":
    Server().serve()
