"""Playwright (Python) adapter: every consequential call goes through the gate first.

    from browser_agent_permissions.adapters.playwright import install
    install()                                  # TerminalApprover by default
    page.get_by_role("button", name="Pay").click()   # -> asks the human first; raises SignoffDenied on no

Patches the public sync and async Locator and Page classes (click, fill, press, check,
select_option, set_input_files, goto, evaluate, ...). Reads are untouched.
The element's role and accessible-ish name are read from the DOM just before the action.
Fields filled on the current page are remembered per page and passed as context.
"""
from __future__ import annotations
import functools, inspect, re

from ..action import Action
from ..context import BOT_PAGE
from ..gate import Gate, load_policy
from ..approvers import TerminalApprover


class SignoffDenied(PermissionError):
    pass


DESCRIBE_JS = """e => {
  const tag = e.tagName.toLowerCase(), type = (e.getAttribute('type') || '').toLowerCase();
  let role = e.getAttribute('role');
  if (!role) role = tag === 'a' ? 'link' : tag === 'select' ? 'combobox' : tag === 'textarea' ? 'textbox'
    : tag === 'button' ? 'button' : tag === 'input' ? (['submit','button','reset','image'].includes(type) ? 'button'
    : ['checkbox','radio','file'].includes(type) ? type : 'textbox') : tag;
  let label = e.getAttribute('aria-label') || '';
  if (!label && e.labels && e.labels.length) label = [...e.labels].map(l => l.innerText).join(' ');
  const name = (label || e.innerText || e.value || e.getAttribute('placeholder') || e.getAttribute('title')
    || e.getAttribute('name') || '').trim().replace(/\\s+/g, ' ').slice(0, 120);
  return {role, name, type};
}"""

_state = {"gate": None, "approver": None, "orig": {}, "pages": {}}

LOCATOR_VERBS = {"click": "click", "dblclick": "dblclick", "tap": "click", "fill": "fill", "type": "type",
                 "press_sequentially": "type", "press": "press", "check": "check", "uncheck": "uncheck",
                 "set_checked": "check", "select_option": "select", "set_input_files": "upload"}
PAGE_SELECTOR_VERBS = {"click": "click", "dblclick": "dblclick", "tap": "click", "fill": "fill", "type": "type",
                       "press": "press", "check": "check", "uncheck": "uncheck", "select_option": "select",
                       "set_input_files": "upload"}


def _value(verb, args, kwargs):
    v = kwargs.get("value", kwargs.get("text", kwargs.get("key", kwargs.get("files", args[0] if args else ""))))
    if isinstance(v, (list, tuple)): v = ", ".join(map(str, v))
    return "" if v is None else str(v)


def _page_ctx(page):
    return _state["pages"].setdefault(id(page), {"url": "", "filled": []})


def _build(verb, page, target, value, url="", script="", page_text=""):
    ctx = _page_ctx(page)
    try:
        cur = page.url
    except Exception:
        cur = ""
    if cur != ctx["url"]:
        ctx["url"], ctx["filled"] = cur, []
    a = Action(verb=verb, page_url=cur, filled=list(ctx["filled"]), tool="playwright",
               bot_check_visible=bool(BOT_PAGE.search(page_text or "")), value=value, url=url, script=script)
    if target:
        a.role, a.name, a.has_target = target.get("role", ""), target.get("name", ""), True
        if verb == "press" and target.get("type") == "submit": a.verb = "submit"
    return a


def _decide(a):
    gate = _state["gate"]
    if not gate.authorize(a, _state["approver"]):
        raise SignoffDenied(f"sign-off layer blocked: {a.summary()}")


def _after(verb, page, a):
    if verb in ("fill", "type", "select", "check"):
        _page_ctx(page)["filled"].append((a.name or "field")[:40])


def _wrap_sync(cls, meth, verb, kind):
    orig = getattr(cls, meth)

    @functools.wraps(orig)
    def w(self, *args, **kwargs):
        if kind == "locator":
            page, loc, rest = self.page, self, args
        else:   # page method
            page = self
            if meth == "goto":
                a = _build("goto", page, None, "", url=str(args[0] if args else kwargs.get("url", "")))
                _decide(a); r = orig(self, *args, **kwargs); _page_ctx(page)["filled"] = []; return r
            if meth == "evaluate":
                a = _build("eval", page, None, "", script=str(args[0] if args else kwargs.get("expression", "")))
                _decide(a); return orig(self, *args, **kwargs)
            sel = args[0] if args else kwargs.get("selector")
            loc, rest = self.locator(sel), args[1:]
        try:
            tgt = loc.evaluate(DESCRIBE_JS, timeout=3000) if hasattr(loc, "evaluate") else None
        except Exception:
            tgt = None
        txt = ""
        if verb in ("click", "dblclick", "press"):
            try: txt = page.inner_text("body", timeout=1000)[:20000]
            except Exception: pass
        a = _build(verb, page, tgt, _value(verb, rest, kwargs), page_text=txt)
        _decide(a)
        r = orig(self, *args, **kwargs)
        _after(verb, page, a)
        return r
    return orig, w


def _wrap_async(cls, meth, verb, kind):
    orig = getattr(cls, meth)

    @functools.wraps(orig)
    async def w(self, *args, **kwargs):
        if kind == "locator":
            page, loc, rest = self.page, self, args
        else:
            page = self
            if meth == "goto":
                a = _build("goto", page, None, "", url=str(args[0] if args else kwargs.get("url", "")))
                _decide(a); r = await orig(self, *args, **kwargs); _page_ctx(page)["filled"] = []; return r
            if meth == "evaluate":
                a = _build("eval", page, None, "", script=str(args[0] if args else kwargs.get("expression", "")))
                _decide(a); return await orig(self, *args, **kwargs)
            sel = args[0] if args else kwargs.get("selector")
            loc, rest = self.locator(sel), args[1:]
        try:
            tgt = await loc.evaluate(DESCRIBE_JS, timeout=3000)
        except Exception:
            tgt = None
        txt = ""
        if verb in ("click", "dblclick", "press"):
            try: txt = (await page.inner_text("body", timeout=1000))[:20000]
            except Exception: pass
        a = _build(verb, page, tgt, _value(verb, rest, kwargs), page_text=txt)
        _decide(a)   # note: the Jev call is blocking (~0.2 s)
        r = await orig(self, *args, **kwargs)
        _after(verb, page, a)
        return r
    return orig, w


def install(gate: Gate | None = None, approver=None):
    """Patch Playwright globally. Call uninstall() to restore."""
    _state["gate"] = gate or Gate(load_policy())
    _state["approver"] = approver if approver is not None else TerminalApprover()
    if _state["orig"]:
        return
    mods = []
    try:
        from playwright import sync_api; mods.append((sync_api, _wrap_sync))
    except ImportError:
        pass
    try:
        from playwright import async_api; mods.append((async_api, _wrap_async))
    except ImportError:
        pass
    for mod, wrap in mods:
        for meth, verb in LOCATOR_VERBS.items():
            if hasattr(mod.Locator, meth):
                o, w = wrap(mod.Locator, meth, verb, "locator"); _state["orig"][(mod.Locator, meth)] = o; setattr(mod.Locator, meth, w)
        for meth, verb in list(PAGE_SELECTOR_VERBS.items()) + [("goto", "goto"), ("evaluate", "eval")]:
            if hasattr(mod.Page, meth):
                o, w = wrap(mod.Page, meth, verb, "page"); _state["orig"][(mod.Page, meth)] = o; setattr(mod.Page, meth, w)


def uninstall():
    for (cls, meth), o in _state["orig"].items():
        setattr(cls, meth, o)
    _state["orig"].clear(); _state["pages"].clear()
