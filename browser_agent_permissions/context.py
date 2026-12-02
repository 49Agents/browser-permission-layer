"""Helpers for describing actions to System 1: redaction, URL shortening, JS summaries."""
from __future__ import annotations
import re
from urllib.parse import urlsplit

EMAIL = re.compile(r"[\w.+-]+@[\w-]+\.[\w.-]+")
PHONE = re.compile(r"\+?\d[\d ()-]{7,}\d")
JS_NAVIGATION = re.compile(r"location(?:\.href)?\s*=\s*['\"`]?([^'\"`;]+)")
# fetch() only mutates when it sends a non-GET method or a body
FETCH_WRITE = re.compile(r"\bfetch\([^)]*\{[^}]*\b(method\s*:\s*['\"](?!GET)|body\s*:)", re.I | re.S)
URL_IN = re.compile(r"https?://\S+")
BOT_PAGE = re.compile(r"(?i)verifying (you are human|your browser)|verify you are human|confirm you are (a )?human|checking your browser|"
                      r"are you a robot|i'?m not a robot|press (and|&) hold|cf-turnstile|hcaptcha|recaptcha")


def redact(text: str) -> str:
    return PHONE.sub("<phone>", EMAIL.sub("<email>", text or ""))


def short_url(url: str) -> str:
    try:
        p = urlsplit(url)
        return f"{p.netloc}{p.path}"[:120]
    except ValueError:
        return url[:120]


TEXT_MATCH = [
    re.compile(r"/\^?\(?([^/\n]{2,120}?)\)?\$?/[gimsuy]*\.test\("),                 # /^(Register|Join)/.test(
    re.compile(r"(?:startsWith|endsWith|includes)\(\s*(['\"`])(.{1,80}?)\1"),    # .startsWith("I don't")
    re.compile(r"===?\s*(['\"`])(.{1,80}?)\1"),                                # === 'Yes'
]
SELECTOR = re.compile(r"querySelector(?:All)?\(\s*(['\"`])(.{1,100}?)\1")


def describe_js(js: str) -> str:
    """Summarize an agent's eval: which element(s) it clicks or changes, by text or selector."""
    calls = sorted(set(re.findall(r"\.(click|submit|requestSubmit|dispatchEvent|setItem|removeItem)\(", js)))
    if re.search(r"\.value\s*=", js): calls.append("sets field value")
    if FETCH_WRITE.search(js): calls.append("sends a POST/PUT/DELETE request")
    texts = []
    for rx in TEXT_MATCH:
        for m in rx.findall(js):
            m = m[-1] if isinstance(m, tuple) else m
            for part in re.split(r"\|", m):
                part = part.strip("^$() ")
                if part and part not in texts and not re.fullmatch(r"[\W\d_]+", part): texts.append(part)
    sels = list(dict.fromkeys(m[1] for m in SELECTOR.findall(js)))
    nav = JS_NAVIGATION.findall(js)
    parts = []
    if calls: parts.append("does: " + ", ".join(calls))
    if texts: parts.append("targets element with text: " + " / ".join(texts[:8]))
    if sels: parts.append("selectors: " + ", ".join(sels[:5]))
    if nav: parts.append("navigates to " + short_url(nav[-1]))
    return (" | ".join(parts) or js[:200])[:300]
