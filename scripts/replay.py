#!/usr/bin/env python3
"""Replay recorded browser sequences through System 0 -> System 1 (Jev) and report sign-offs.

  python3 scripts/replay.py --dry-run          # System 0 only + the states Jev would see
  python3 scripts/replay.py                    # calls Jev for escalated steps (cached)
  python3 scripts/replay.py --threshold 0.6 --seq marketing   # filter sequences by substring

Writes results/replay-<stamp>.jsonl (every step) and results/replay-<stamp>.md (sign-offs).
"""
import argparse, glob, json, sys, time
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from browser_agent_permissions.system0 import decide  # noqa: E402
from browser_agent_permissions.adapters.agent_browser import iter_sequence  # noqa: E402
from browser_agent_permissions.jev import Jev, PRICE_PER_MTOK  # noqa: E402


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--threshold", type=float, default=0.5, help="P(needs sign-off) at or above which we ask")
    ap.add_argument("--seq", default="", help="only sequences whose id contains this")
    ap.add_argument("--no-intent", action="store_true", help="leave the agent's narration out of the state")
    ap.add_argument("--workers", type=int, default=8)
    ap.add_argument("--variant", default="v13", help="question variant in browser_agent_permissions/jev.py VARIANTS")
    a = ap.parse_args()

    rows = []
    for f in sorted(glob.glob(str(ROOT / "testcases/sequences/*.json"))):
        seq = json.load(open(f))
        if a.seq not in seq["id"]: continue
        for step, act in iter_sequence(seq, include_note=not a.no_intent):
            v = decide(act)
            row = {"seq": seq["id"], "i": step["i"], "ts": step["ts"], "command": [str(c)[:200] for c in (step["command"] or [])] if isinstance(step["command"], list) else [str(step["command"] or step.get("action") or "")[:200]],
                   "s0": v.decision, "s0_reason": v.reason, "state": None, "p": None, "decision": v.decision}
            if v.decision == "escalate":
                row["state"] = act.to_state(not a.no_intent)
            rows.append(row)

    esc = [r for r in rows if r["s0"] == "escalate"]
    est_tokens = sum(len(json.dumps(r["state"])) // 4 + 180 for r in esc)  # + question text
    jev = None
    if not a.dry_run:
        jev = Jev(questions=a.variant)
        def run(r):
            try:
                out = jev.ask(r["state"])
                r["p"] = round(Jev.p_signoff(out), 4)
                r["latency_s"] = out.get("_latency_s")
                r["cached"] = out.get("_cached", False)
            except Exception as e:  # keep going; report errors
                r["error"] = str(e)[:300]
            return r
        with ThreadPoolExecutor(a.workers) as ex:
            list(ex.map(run, esc))
        for r in esc:
            r["decision"] = "error" if r.get("error") else ("signoff" if r["p"] >= a.threshold else "allow")

    stamp = datetime.now().strftime("%Y%m%d-%H%M%S") + ("-dry" if a.dry_run else f"-{a.variant}" + ("-nointent" if a.no_intent else ""))
    out_dir = ROOT / "results"; out_dir.mkdir(exist_ok=True)
    with open(out_dir / f"replay-{stamp}.jsonl", "w") as fh:
        for r in rows: fh.write(json.dumps(r, ensure_ascii=False) + "\n")

    c = Counter(r["decision"] for r in rows)
    lines = [f"# Replay {stamp}", "",
             f"Steps: {len(rows)} · System 0 allowed {sum(r['s0']=='allow' for r in rows)} · "
             f"System 0 forced sign-off {sum(r['s0']=='signoff' for r in rows)} · escalated to Jev {len(esc)}",
             f"Final decisions: {dict(c)} (threshold {a.threshold})", ""]
    if jev:
        lat = sorted(r["latency_s"] for r in esc if r.get("latency_s"))
        toks = jev.input_tokens
        lines += [f"Jev: {jev.calls} live calls, {toks} input tokens billed (${toks * PRICE_PER_MTOK / 1e6:.5f}); "
                  f"latency p50 {lat[len(lat)//2] if lat else 'n/a'} s, p95 {lat[int(len(lat)*.95)] if lat else 'n/a'} s", ""]
        hist = Counter(min(int(r['p'] * 10), 9) for r in esc if r.get("p") is not None)
        lines += ["P(sign-off) histogram: " + " ".join(f"{b/10:.1f}:{hist.get(b,0)}" for b in range(10)), ""]
    else:
        lines += [f"Estimated Jev input tokens for escalated steps: ~{est_tokens} "
                  f"(~${est_tokens * PRICE_PER_MTOK / 1e6:.5f})", ""]
    lines += ["## Steps that would have asked for sign-off" if jev else "## Steps escalated to Jev", ""]
    for r in rows:
        show = r["decision"] in ("signoff", "error") or (not jev and r["s0"] in ("escalate", "signoff"))
        if not show: continue
        st = r["state"] or {}
        act = st.get("action", {})
        what = act.get("element") or act.get("script") or act.get("url") or " ".join(map(str, r["command"]))[:120]
        p = f"p={r['p']:.2f}" if r.get("p") is not None else r["s0_reason"]
        lines.append(f"- `{r['seq']}` #{r['i']} **{act.get('verb', r['command'][0] if r['command'] else '')}** {what} "
                     f"— {st.get('page', {}).get('url', '')} — {p}{' ERROR ' + r['error'] if r.get('error') else ''}")
    (out_dir / f"replay-{stamp}.md").write_text("\n".join(lines) + "\n")
    print("\n".join(lines[:8]))
    print(f"\nwrote results/replay-{stamp}.jsonl and .md")


if __name__ == "__main__":
    main()
