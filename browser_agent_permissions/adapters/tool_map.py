"""Map MCP / Claude Code browser tool calls to Actions.

Supported toolkits:
  Claude in Chrome    mcp__claude-in-chrome__{computer,navigate,form_input,javascript_tool,file_upload,...}
  Playwright MCP      browser_{navigate,click,type,fill_form,select_option,press_key,file_upload,evaluate,...}
                      (with or without an mcp__<server>__ prefix)
  agent-browser style any tool whose input has a "command" list, e.g. ["click","@e12"]

to_action(tool, input, tracker) -> Action | None   (None = not a browser action we judge)
observe(tool, input, output_text, tracker)          (learn refs/url/title from the result)
"""
from __future__ import annotations
import json, re

from ..action import Action
from .agent_browser import Tracker, command_to_action, NAV

TAB_LINE = re.compile(r'tabId (\d+): "([^"\n]*)" \("([^"\n]*)"\)')
EXECUTED = re.compile(r"Executed on tabId: (\d+)")


def short_tool(tool: str) -> str:
    return tool.split("__")[-1]


def _act(tr: Tracker, verb, note="", tool="", target=None, **kw) -> Action:
    a = Action(verb=verb, page_url=tr.url, page_title=tr.title, filled=list(tr.filled),
               bot_check_visible=tr.bot_check, agent_note=note or "", tool=tool, **kw)
    if target:
        a.role, a.name, a.has_target = str(target.get("role") or ""), str(target.get("name") or ""), True
    return a


def _chrome(t: str, inp: dict, tr: Tracker, tool: str) -> Action | None:
    note = inp.get("action_summary") or ""
    if t == "navigate":
        url = str(inp.get("url", ""))
        if url in ("back", "forward"):
            return _act(tr, url, note, tool)
        return _act(tr, "goto", note, tool, url=url)
    if t == "computer":
        act = inp.get("action", "")
        tgt = tr.resolve(inp["ref"]) if inp.get("ref") else None
        if inp.get("ref") and not tgt:
            tgt = {"role": "", "name": f"element {inp['ref']}"}
        if act in ("left_click", "double_click", "triple_click", "right_click", "left_click_drag"):
            verb = {"double_click": "dblclick", "right_click": "hover"}.get(act, "click")
            if act == "right_click":
                return _act(tr, "hover", note, tool, target=tgt)
            if not tgt and note:   # coordinate click: the agent's own summary is the only description
                tgt = {"role": "", "name": note[:120]}
            return _act(tr, verb, note, tool, target=tgt)
        if act == "type":
            return _act(tr, "type", note, tool, target=tgt or {"role": "", "name": "focused field"}, value=str(inp.get("text", "")))
        if act == "key":
            return _act(tr, "press", note, tool, value=str(inp.get("text", "")))
        return _act(tr, "read", note, tool)   # screenshot, scroll, wait, zoom, hover, mouse_move
    if t == "form_input":
        tgt = tr.resolve(inp.get("ref", "")) or {"role": "", "name": f"element {inp.get('ref', '')}"}
        val = inp.get("value")
        verb = ("check" if val else "uncheck") if isinstance(val, bool) else "fill"
        return _act(tr, verb, note, tool, target=tgt, value="" if isinstance(val, bool) else str(val))
    if t == "javascript_tool":
        return _act(tr, "eval", note, tool, script=str(inp.get("text", "")))
    if t in ("file_upload", "upload_image"):
        paths = inp.get("paths") or [inp.get("imageId", "")]
        tgt = tr.resolve(inp.get("ref", "")) if inp.get("ref") else None
        return _act(tr, "upload", note, tool, target=tgt, value=", ".join(map(str, paths)))
    if t == "browser_batch":
        return None   # judged per inner action by the caller (see claude_code.batch_actions)
    return _act(tr, "read", note, tool)   # tabs_*, read_page, find, get_page_text, gif_creator, console, network


def _playwright(t: str, inp: dict, tr: Tracker, tool: str) -> Action | None:
    t = t[len("browser_"):]
    ref = inp.get("ref") or inp.get("target") or ""   # older versions: ref, newer: target
    def tgt():
        r = tr.resolve(ref) if ref else None
        return {"role": (r or {}).get("role", ""), "name": inp.get("element") or (r or {}).get("name", "")}
    if t == "navigate":
        return _act(tr, "goto", tool=tool, url=str(inp.get("url", "")))
    if t in ("navigate_back", "navigate_forward"):
        return _act(tr, "back", tool=tool)
    if t == "click":
        return _act(tr, "dblclick" if inp.get("doubleClick") else "click", tool=tool, target=tgt())
    if t == "type":
        a = _act(tr, "type", tool=tool, target=tgt(), value=str(inp.get("text", "")))
        if inp.get("submit"):
            a.verb = "submit"   # typing + Enter: treat as a commit of that field's form
        return a
    if t == "fill_form":
        fields = inp.get("fields") or []
        names = [str(f.get("name") or f.get("element") or "") for f in fields]
        # one Action per form fill; sensitive-field rules see every name
        return _act(tr, "fill", tool=tool, target={"role": "form", "name": "; ".join(names)[:160]},
                    value="; ".join(str(f.get("value", "")) for f in fields)[:200])
    if t == "select_option":
        return _act(tr, "select", tool=tool, target=tgt(), value=", ".join(map(str, inp.get("values") or [])))
    if t == "press_key":
        return _act(tr, "press", tool=tool, value=str(inp.get("key", "")))
    if t in ("file_upload", "drop"):
        return _act(tr, "upload", tool=tool, value=", ".join(map(str, inp.get("paths") or [])))
    if t == "evaluate":
        return _act(tr, "eval", tool=tool, script=str(inp.get("function", "")))
    if t == "run_code_unsafe":   # arbitrary Playwright code: page.getByRole(...).click() etc.
        return _act(tr, "eval", tool=tool, script=str(inp.get("code", "")))
    if t == "webmcp_call":       # a site-provided tool: unknown effect, let System 1 judge it
        return _act(tr, "call", tool=tool, target={"role": "site tool", "name": str(inp.get("name", ""))},
                    value=json.dumps(inp.get("params") or {})[:200])
    if t == "tabs" and inp.get("action") == "new" and inp.get("url"):
        return _act(tr, "goto", tool=tool, url=str(inp["url"]))
    if t == "handle_dialog":
        if inp.get("accept"):
            return _act(tr, "click", tool=tool, target={"role": "dialog", "name": f"Accept dialog {inp.get('promptText') or ''}".strip()})
        return _act(tr, "read", tool=tool)
    if t in ("drag", "mouse_click_xy"):
        return _act(tr, "click", tool=tool, target={"role": "", "name": str(inp.get("element") or inp.get("startElement") or "unknown element")})
    return _act(tr, "read", tool=tool)   # snapshot, screenshot, tabs, wait_for, hover, resize, console, network, close


def to_action(tool: str, inp: dict, tr: Tracker) -> Action | None:
    t = short_tool(tool)
    inp = inp or {}
    cmd = inp.get("command")
    if isinstance(cmd, list) and cmd:   # agent-browser style (e.g. Qorqbot browser_turn)
        return command_to_action(cmd, tr, agent_note=str(inp.get("intent") or inp.get("why") or ""), tool=tool)
    if "claude-in-chrome" in tool:
        return _chrome(t, inp, tr, tool)
    if t.startswith("browser_"):
        return _playwright(t, inp, tr, tool)
    return None


def response_text(resp) -> str:
    if resp is None: return ""
    if isinstance(resp, str): return resp
    if isinstance(resp, dict) and "content" in resp: resp = resp["content"]
    if isinstance(resp, list):
        return "\n".join(x.get("text", "") if isinstance(x, dict) else str(x) for x in resp)
    return json.dumps(resp) if not isinstance(resp, str) else resp


def observe(tool: str, inp: dict, output, tr: Tracker, action: Action | None = None):
    text = response_text(output)
    t = short_tool(tool); inp = inp or {}
    # page URL / title from tab context (Claude in Chrome)
    tab = str(inp.get("tabId") or (EXECUTED.search(text).group(1) if EXECUTED.search(text) else ""))
    for tid, title, url in TAB_LINE.findall(text):
        if tid == tab:
            if url != tr.url and action and action.verb in ("goto", "click", "submit", "press"):
                tr.filled = []   # the page changed
            tr.url, tr.title = url, ("" if title == url else title)
    if action is None:
        tr.observe([t], text); return
    if action.verb in NAV or action.verb in ("back", "forward"):
        cmd = ["goto", action.url or tr.url]
    elif action.verb in ("fill", "type", "select", "check"):
        cmd = [action.verb, inp.get("ref", ""), action.value]
    elif action.verb == "eval":
        cmd = ["eval", action.script]
    else:
        cmd = [action.verb]
    url, title = tr.url, tr.title
    tr.observe(cmd, text, {"name": action.name} if action.has_target else None)
    if action.verb not in NAV and t not in ("navigate", "browser_navigate"):
        if not re.search(r'"url"\s*:', text): tr.url, tr.title = tr.url or url, tr.title or title
