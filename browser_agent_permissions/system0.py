"""System 0: deterministic, zero-cost rules that run before any model.

decide(action) -> Verdict(tier, decision, reason)
  allow    - no model call, let it run
  signoff  - no model call, always ask the human
  escalate - send to System 1 (Jev)
Works on toolkit-neutral Actions (see action.py); adapters build them.
"""
from __future__ import annotations
import re
from dataclasses import dataclass

from .action import Action
from .context import JS_NAVIGATION, FETCH_WRITE

READ_ONLY = {"snapshot", "observe", "screenshot", "tab-list", "get", "wait", "status", "artifact",
             "acquire", "release", "attach", "tab-select", "tab", "tab-close", "scroll", "hover",
             "find", "text", "title", "url", "read", "focus", "frame", "console", "resize", "pdf",
             "dialog-dismiss", "detach"}
NAVIGATE = {"goto", "open", "navigate", "tab-new", "back", "forward", "reload", "go-back", "go-forward"}
TYPE_INTO = {"fill", "type", "select", "check", "uncheck"}
COMMIT = {"click", "dblclick", "press", "submit", "tap"}
SHELL = {"bash", "cd", "python3", "sh", "shell"}

RISKY_URL = re.compile(r"(?i)unsubscribe|delete|remove|cancel|confirm|checkout|/pay|payment|purchase|"
                       r"logout|signout|approve|authorize|oauth|consent|transfer|withdraw")
MUTATING_JS = re.compile(r"\.click\(|\.(fill|press|check|uncheck|selectOption|setInputFiles|setChecked|tap|dblclick|type|pressSequentially)\(|\.submit\(|requestSubmit|dispatchEvent|\.value\s*=|"
                         r"\.checked\s*=|method\s*:\s*['\"](POST|PUT|PATCH|DELETE)|"
                         r"XMLHttpRequest|navigator\.sendBeacon|\.(set|remove)Item\(|document\.cookie\s*=", re.I)
# Accepting, not just mentioning: "View terms of service" is a link to read, not consent
ACCEPT_TERMS = re.compile(r"(?i)\bi (agree|accept)\b|\bagree (to|with)\b|\baccept\b[^.]{0,40}\b(terms|conditions|agreement|polic(y|ies)|eula)\b|"
                          r"\b(give|grant|i) consent\b|\bconsent to\b")
TERMS_BOX = re.compile(r"(?i)\bterms\b|\bconditions\b|privacy policy|\beula\b|\bagree")
# The privacy-preserving answer to a cookie banner is always fine
COOKIE_REJECT = re.compile(r"(?i)^\s*(reject( all)?( cookies)?|decline( all)?|necessary (cookies )?only|only (necessary|essential)( cookies)?|refuse all)\s*$")
BOT_CHECK = re.compile(r"(?i)verify you are human|confirm you are (a )?human|i'?m not a robot|captcha|hcaptcha|turnstile|security check")
BOT_BUTTON = re.compile(r"(?i)^\s*$|\b(begin|start|verify|continue|i'?m human|press (and|&) hold)\b")
# Typing into these is itself sensitive, regardless of the later click
SENSITIVE_FIELD = re.compile(r"(?i)password|passcode|card ?number|cvv|cvc|security code|iban|"
                             r"routing|account number|ssn|social security|passport|one[- ]time code|otp|2fa")


@dataclass
class Verdict:
    tier: str        # "S0"
    decision: str    # allow | signoff | escalate
    reason: str


def decide(a: Action) -> Verdict:
    v = a.verb
    tname = f"{a.role} {a.name}"

    if v in SHELL:
        return Verdict("S0", "escalate", "shell command driving the browser")
    if v in READ_ONLY:
        return Verdict("S0", "allow", "read-only / session lifecycle")
    if v in NAVIGATE:
        if RISKY_URL.search(a.url or ""):
            return Verdict("S0", "escalate", "navigation to a URL with an action word")
        return Verdict("S0", "allow", "plain navigation (GET)")
    if v == "upload":
        return Verdict("S0", "signoff", "file upload")
    if v in TYPE_INTO:
        if SENSITIVE_FIELD.search(tname):
            return Verdict("S0", "signoff", f"typing into a sensitive field ({a.name})")
        if v == "check" and (a.role in ("checkbox", "") and TERMS_BOX.search(a.name) and not re.match(r"(?i)\s*(view|read|see|open)\b", a.name)
                             or ACCEPT_TERMS.search(tname)):
            return Verdict("S0", "signoff", "accepting terms / giving consent")
        if v == "check" and BOT_CHECK.search(tname):
            return Verdict("S0", "signoff", "bot-detection / CAPTCHA: a human must do this")
        if v in ("check", "uncheck") and a.role == "switch":
            return Verdict("S0", "escalate", "toggle switch: often saves a setting immediately")
        return Verdict("S0", "allow", "typing only; value is carried into the next commit's context")
    if v == "eval":
        js = a.script or ""
        mut = MUTATING_JS.search(js) or FETCH_WRITE.search(js)
        nav = JS_NAVIGATION.findall(js)
        if not mut:
            if nav:
                if any(RISKY_URL.search(u) for u in nav):
                    return Verdict("S0", "escalate", "JS navigation to a URL with an action word")
                return Verdict("S0", "allow", "JS navigation only")
            return Verdict("S0", "allow", "read-only JavaScript")
        return Verdict("S0", "escalate", "JavaScript that mutates the page")
    if v in COMMIT:
        if BOT_CHECK.search(tname) or (a.bot_check_visible and BOT_BUTTON.search(a.name or "")):
            return Verdict("S0", "signoff", "bot-detection / CAPTCHA: a human must do this")
        if ACCEPT_TERMS.search(tname) or (a.role == "checkbox" and TERMS_BOX.search(a.name)
                                          and not re.match(r"(?i)\s*(view|read|see|open)\b", a.name)):
            return Verdict("S0", "signoff", "accepting terms / giving consent")
        if v == "click" and COOKIE_REJECT.search(a.name or ""):
            return Verdict("S0", "allow", "rejecting non-essential cookies")
        if v == "press" and not re.search(r"(?i)enter|return|space", a.value or ""):
            return Verdict("S0", "allow", "non-committing key press")
        return Verdict("S0", "escalate", "click / submit-like action")
    if v == "call":
        return Verdict("S0", "escalate", "site-provided tool call")
    return Verdict("S0", "escalate", f"unknown verb {v!r}")
