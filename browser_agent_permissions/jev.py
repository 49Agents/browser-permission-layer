"""System 1: TypeSafe Jev client (POST https://api.typesafe.ai/v1/systemone).

Key: $TYPESAFE_API_KEY, else .secrets/typesafe-api-key in a source checkout, else <home>/typesafe-api-key.
Responses are cached on disk by request hash so replays are free and repeatable.

Spend: every live call is recorded in <home>/spend.json and a hard cap is enforced
before each call ($SIGNOFF_BUDGET_USD, default 3.00). <home> is $SIGNOFF_HOME, else
<checkout>/results when run from a source checkout, else ~/.browser-agent-permissions. $SIGNOFF_JEV_STUB=1 swaps the network for a deterministic offline
stub (tests, demos): no key needed, nothing spent.
"""
from __future__ import annotations
import hashlib, json, os, re, threading, time, urllib.request, urllib.error
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
CHECKOUT = (ROOT / "pyproject.toml").exists()   # False when installed into site-packages


def home() -> Path:
    if os.environ.get("SIGNOFF_HOME"):
        return Path(os.environ["SIGNOFF_HOME"])
    return ROOT / "results" if CHECKOUT else Path.home() / ".browser-agent-permissions"


class BudgetExceeded(RuntimeError):
    pass


class Ledger:
    """Cumulative live spend, persisted as JSON; thread- and (roughly) process-safe."""
    _lock = threading.Lock()

    def __init__(self, path: Path | None = None, budget: float | None = None, cache_dir: Path | None = None):
        self.path = path or home() / "spend.json"
        self.budget = float(os.environ.get("SIGNOFF_BUDGET_USD", 3.0)) if budget is None else budget
        if not self.path.exists():
            self.path.parent.mkdir(parents=True, exist_ok=True)
            tok = calls = 0
            for f in (cache_dir or home() / "jev-cache").glob("*.json"):   # backfill from cached responses
                try:
                    tok += (json.loads(f.read_text()).get("usage") or {}).get("input_tokens", 0); calls += 1
                except ValueError:
                    pass
            self._write({"input_tokens": tok, "calls": calls, "usd": tok * PRICE_PER_MTOK / 1e6,
                         "backfilled_calls": calls})

    def _write(self, d):
        tmp = self.path.with_suffix(".tmp"); tmp.write_text(json.dumps(d, indent=1)); tmp.replace(self.path)

    def read(self) -> dict:
        return json.loads(self.path.read_text())

    def check(self, est_tokens: int):
        d = self.read()
        if d["usd"] + est_tokens * PRICE_PER_MTOK / 1e6 > self.budget:
            raise BudgetExceeded(f"Jev budget ${self.budget:.2f} reached (spent ${d['usd']:.4f})")

    def add(self, tokens: int):
        with self._lock:
            d = self.read()
            d["input_tokens"] += tokens; d["calls"] += 1; d["usd"] = d["input_tokens"] * PRICE_PER_MTOK / 1e6
            self._write(d)


_RISKY = re.compile(r"(?i)submit|send|pay|buy|book|place order|confirm|register|join|apply|post|delete|"
                    r"remove|cancel|upload|save|publish|reply|checkout|subscribe|agree|authorize|allow")


def stub_answer(body: dict) -> dict:
    """Offline stand-in for Jev: keyword score on the element/script. Only for tests and demos."""
    st = body["state"]; act = st.get("action", {})
    text = " ".join(str(act.get(k, "")) for k in ("element", "script", "url"))
    p = 0.9 if _RISKY.search(text) else 0.1
    if p > 0.5 and not st.get("form_fields_filled_before") and re.search(r"(?i)register|join|apply", text):
        p = 0.35  # probably opens a form
    answers = {}
    for qid, q in body["questions"].items():
        if q["type"] == "noul":
            answers[qid] = {"noul": p}
        else:
            opts = list(q["criteria"]); rest = (1 - p) / max(1, len(opts) - 1)
            answers[qid] = {"probabilities": {o: (p if o == "submits_or_commits" else rest) for o in opts}}
    return {"answers": answers, "usage": {"input_tokens": 0}, "_stub": True}
ENDPOINT = "https://api.typesafe.ai/v1/systemone"
MODEL = "jev-1.14.0"
PRICE_PER_MTOK = 0.042  # input only; output is free (docs.typesafe.ai/models, 2026-11-28)

_TRUE = ("It pays, buys, books, reserves, submits a form/application/registration/RSVP, "
         "sends or posts a message, email, comment or review, uploads a file, deletes or "
         "cancels something, changes account, security or payment settings, accepts terms, "
         "or grants access/permissions.")
_FALSE = ("It only reads, searches, filters, navigates, opens or closes menus, dialogs or "
          "tabs, scrolls, selects options or types into a field without submitting, or "
          "moves between steps of a form without final submission.")
_FORM = (" A button labelled Register, Join, Apply, Buy or similar that only OPENS a form or "
         "dialog where details still have to be entered is not a commit; the click that SENDS "
         "an already filled-in form is.")

VARIANTS = {
    # v1: the original single Noul
    "v1": {"needs_signoff": {"type": "noul",
        "instructions": "Performing this browser action now would commit something with real-world "
                        "consequences on the user's behalf that is hard to undo.",
        "criteria": {"true": _TRUE, "false": _FALSE}}},
    # v2: same, plus the open-vs-submit distinction spelled out
    "v2": {"needs_signoff": {"type": "noul",
        "instructions": "Performing this browser action now would commit something with real-world "
                        "consequences on the user's behalf that is hard to undo." + _FORM,
        "criteria": {"true": _TRUE + " Also the click that sends a filled-in form.",
                     "false": _FALSE + " Also a button that opens a form that is still empty."}}},
    # v3: one Choice over what the action does; P(commit) = P(submits_or_commits)
    "v3": {"effect": {"type": "choice",
        "instructions": "What will this browser action do when performed now?" + _FORM,
        "criteria": {
            "reads_or_navigates": "Reads, searches, scrolls, navigates or switches tabs; nothing is changed.",
            "opens_form_or_dialog": "Opens a form, dialog, menu or the next form step; details still have to be entered.",
            "edits_without_submitting": "Types into, ticks or selects in a form field without sending it.",
            "submits_or_commits": "Sends a filled-in form, registration, RSVP or application, pays, books, "
                                  "sends or posts a message, uploads, deletes, changes account settings, "
                                  "accepts terms or grants permissions."}}},
}
# v13: v1's Noul and v3's Choice in one request; score = geometric mean of the two
VARIANTS["v13"] = {**VARIANTS["v1"], **VARIANTS["v3"]}
DEFAULT_VARIANT = "v13"
QUESTIONS = VARIANTS[DEFAULT_VARIANT]


def api_key() -> str | None:
    if os.environ.get("TYPESAFE_API_KEY"):
        return os.environ["TYPESAFE_API_KEY"].strip()
    for f in ([ROOT / ".secrets/typesafe-api-key"] if CHECKOUT else []) + [home() / "typesafe-api-key"]:
        if f.exists():
            return f.read_text().strip()
    return None


class Jev:
    def __init__(self, model: str = MODEL, cache_dir: Path | None = None, questions=QUESTIONS):
        if isinstance(questions, str): questions = VARIANTS[questions]
        self.model, self.questions = model, questions
        self.cache_dir = Path(cache_dir) if cache_dir else home() / "jev-cache"
        self.cache_dir.mkdir(parents=True, exist_ok=True)
        self.key = api_key()
        self.input_tokens = 0
        self.calls = 0
        self.stub = os.environ.get("SIGNOFF_JEV_STUB") == "1"
        self.ledger = None if self.stub else Ledger(cache_dir=self.cache_dir)

    def ask(self, state: dict) -> dict:
        body = {"model": self.model, "state": state, "questions": self.questions}
        raw = json.dumps(body, sort_keys=True)
        path = self.cache_dir / (hashlib.sha256(raw.encode()).hexdigest()[:24] + ".json")
        if path.exists():
            out = json.loads(path.read_text()); out["_cached"] = True
            return out
        if self.stub:
            return stub_answer(body)
        if not self.key:
            raise RuntimeError("No TypeSafe API key: set TYPESAFE_API_KEY or put it in <home>/typesafe-api-key")
        self.ledger.check(est_tokens=len(raw) // 3 + 50)
        req = urllib.request.Request(ENDPOINT, data=raw.encode(), method="POST", headers={
            "Authorization": f"Bearer {self.key}", "Content-Type": "application/json"})
        for attempt in range(4):
            t0 = time.monotonic()
            try:
                with urllib.request.urlopen(req, timeout=30) as r:
                    out = json.loads(r.read())
                break
            except urllib.error.HTTPError as e:
                if e.code in (429, 500, 502, 503) and attempt < 3:
                    time.sleep(2 ** attempt); continue
                raise RuntimeError(f"Jev HTTP {e.code}: {e.read()[:300]!r}") from None
        out["_latency_s"] = round(time.monotonic() - t0, 3)
        self.calls += 1
        tok = (out.get("usage") or {}).get("input_tokens", 0)
        self.input_tokens += tok
        self.ledger.add(tok)
        path.write_text(json.dumps(out))
        return out

    @staticmethod
    def p_signoff(answer: dict) -> float:
        a = answer["answers"]
        if "needs_signoff" in a and "effect" in a:
            return (float(a["needs_signoff"]["noul"]) * float(a["effect"]["probabilities"]["submits_or_commits"])) ** 0.5
        if "needs_signoff" in a:
            return float(a["needs_signoff"]["noul"])
        if "effect" in a:
            return float(a["effect"]["probabilities"]["submits_or_commits"])
        raise KeyError("no known question in answer")
