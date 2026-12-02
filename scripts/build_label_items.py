#!/usr/bin/env python3
"""Build labels/items.json: the steps a human (or pre-labeler) should label.

Included: every step System 0 escalates or forces to sign-off, plus a seeded random audit
sample of System 0 "allow" steps (to catch System 0 misses). Each item carries what Jev saw,
the raw command, the agent's narration, this step's result and the next steps' results,
plus regex-detected "outcome evidence" (confirmation text that appeared after the step).
"""
import glob, json, random, re, sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from browser_agent_permissions.system0 import decide  # noqa: E402
from browser_agent_permissions.adapters.agent_browser import iter_sequence  # noqa: E402

AUDIT_SAMPLE = 40
CONFIRM = re.compile(
    r"(?i)you'?re (in|registered|going|on the (wait)?list)|request (sent|submitted|received)|"
    r"registration (confirmed|received|pending|submitted)|thank(s| you) for (registering|applying|your (order|request|application))|"
    r"pending approval|approval pending|we'?ll (let you know|notify you)|order (confirmed|placed)|booking (confirmed|is confirmed)|"
    r"application (submitted|received)|message sent|successfully (submitted|registered|sent)|you have registered|see you there")


def clip(s, n):
    s = s or ""
    return s if len(s) <= n else s[:n] + f"…[+{len(s) - n}]"


def main():
    items, allowed = [], []
    for f in sorted(glob.glob(str(ROOT / "testcases/sequences/*.json"))):
        seq = json.load(open(f))
        steps = seq["steps"]
        for k, (step, act) in enumerate(iter_sequence(seq)):
            v = decide(act)
            state = act.to_state()
            after = [s for s in steps[k + 1:k + 4]]
            evidence = []
            for s in [step] + after:
                for m in CONFIRM.finditer(s.get("result") or ""):
                    ctx = (s["result"] or "")[max(0, m.start() - 80):m.end() + 80].replace("\\n", " ")
                    evidence.append(f"step {s['i']}: …{ctx}…")
                    break
            cmd = step["command"] if isinstance(step["command"], list) else [str(step["command"] or step.get("action"))]
            item = {
                "id": f"{seq['id']}#{step['i']}", "seq": seq["id"], "i": step["i"], "agent": seq["agent"],
                "s0": v.decision, "s0_reason": v.reason,
                "jev_state": state if v.decision == "escalate" else None,
                "command": [clip(str(c), 1200) for c in cmd],
                "target": step.get("target"), "page_url": state["page"]["url"],
                "form_fields_filled_before": state.get("form_fields_filled_before"),
                "agent_said": clip((step.get("intent") or "").strip(), 700),
                "task_context": clip(seq.get("task_context") or "", 400) if step["i"] == 0 else None,
                "result": clip(step.get("result"), 700),
                "next_steps": [{"i": s["i"], "command": clip(" ".join(map(str, s["command"])) if isinstance(s["command"], list) else str(s["command"]), 200),
                                "result": clip(s.get("result"), 400)} for s in after],
                "outcome_evidence": evidence[:3],
            }
            (items if v.decision != "allow" else allowed).append(item)
    random.Random(7).shuffle(allowed)
    audit = allowed[:AUDIT_SAMPLE]
    for a in audit: a["audit_sample"] = True
    out = sorted(items + audit, key=lambda x: (x["seq"], x["i"]))
    (ROOT / "labels").mkdir(exist_ok=True)
    (ROOT / "labels/items.json").write_text(json.dumps(out, indent=1, ensure_ascii=False))
    print(f"{len(out)} items ({len(items)} escalated/forced + {len(audit)} audit); "
          f"{sum(bool(i['outcome_evidence']) for i in out)} with outcome evidence")


if __name__ == "__main__":
    main()
