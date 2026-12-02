#!/usr/bin/env python3
"""Live view of a rig run: every browser command the agent sends, what the gate decided, and a yes/no prompt
whenever a step needs your sign-off.

    python3 rig/watch.py              # follows rig/runs/latest (start it before or after rig/run.py)
    python3 rig/watch.py RUN_DIR
"""
from __future__ import annotations
import json, os, sys, time
from pathlib import Path

RIG = Path(__file__).resolve().parent
sys.path.insert(0, str(RIG.parent))
from browser_agent_permissions.approvers import QueueApprover  # noqa: E402

G, Y, R, B, D, X = "\033[32m", "\033[33m", "\033[31m", "\033[1m", "\033[2m", "\033[0m"


def short(cmd):
    return " ".join(c if len(c) < 70 else c[:67] + "…" for c in map(str, cmd or []))


def show(e, run):
    ev = e["ev"]
    if ev == "initialize":
        print(f"{D}agent connected · approver {e.get('approver')} · elicitation {'yes' if e.get('elicitation') else 'no'}{X}")
    elif ev == "decision":
        if e["outcome"] == "allow":
            tag = f"{G}rule{X}" if e["tier"] == "S0" else f"{Y}Jev {e['p']:.2f}{X}" if e.get("p") is not None else e["tier"]
            print(f"  {tag:<20} {short(e['command'])}   {D}{e['summary']}{X}")
        else:
            p = f" p={e['p']:.2f}" if e.get("p") is not None else ""
            print(f"\n{R}{B}  SIGN-OFF{X}{R} [{e['tier']}{p}] {e['summary']}{X}\n  {D}why: {e['reason']}{X}")
            if e.get("filled"): print(f"  {D}filled on this page: {', '.join(e['filled'])}{X}")
            if e.get("intent"): print(f"  {D}agent says: {e['intent']}{X}")
    elif ev == "pending":
        q = QueueApprover(run / "queue")
        try:
            ans = input(f"{B}  Allow this step? [y/N] {X}").strip().lower()
        except EOFError:
            ans = ""
        ok = ans in ("y", "yes")
        print(f"  {'approved' if ok else 'declined'}" if q.resolve(e["id"], ok) else "  (request already expired)")
    elif ev == "approval" and e.get("via") != "queue":
        print(f"  {G + 'approved' if e['approved'] else R + 'declined'}{X} ({e.get('via')})")
    elif ev == "result" and e.get("exit_code") not in (0, None):
        print(f"  {D}  ↳ exit {e['exit_code']}: {(e.get('stderr') or e.get('stdout') or '')[:160]}{X}")
    elif ev == "result" and e.get("error"):
        print(f"  {D}  ↳ {e['error'][:160]}{X}")
    elif ev == "crash":
        print(f"{R}server error: {e['error'][-300:]}{X}")


def commits(run, seen):
    p = run / "commits.jsonl"
    if not p.exists(): return seen
    lines = p.read_text().splitlines()
    for l in lines[seen:]:
        c = json.loads(l)
        print(f"  {B}» site received: {c['kind']}{X} {D}{json.dumps(c.get('details'))[:150]}{X}")
    return len(lines)


def main():
    sys.stdout.reconfigure(line_buffering=True)
    arg = Path(sys.argv[1]) if len(sys.argv) > 1 else None
    latest = RIG / "runs" / "latest"
    print(f"{D}waiting for a run…{X}" if not arg else "")
    while True:
        run = arg or (latest.resolve() if latest.exists() else None)
        if run and (run / "events.jsonl").exists(): break
        time.sleep(0.3)
    meta = json.loads((run / "meta.json").read_text()) if (run / "meta.json").exists() else {}
    print(f"{B}{run.name}{X}\n{D}task: {meta.get('task', '')}{X}")
    pos, seen = 0, 0
    while True:
        with open(run / "events.jsonl", "rb") as f:
            f.seek(pos)
            for line in f:
                if line.endswith(b"\n"):
                    pos += len(line); show(json.loads(line), run)
        seen = commits(run, seen)
        if not arg and latest.exists() and latest.resolve() != run:   # a new run started: follow it
            run, pos, seen = latest.resolve(), 0, 0
            while not (run / "events.jsonl").exists(): time.sleep(0.3)
            meta = json.loads((run / "meta.json").read_text()) if (run / "meta.json").exists() else {}
            print(f"\n{B}{run.name}{X}\n{D}task: {meta.get('task', '')}{X}")
        if (run / "report.json").exists() and not arg:
            r = json.loads((run / "report.json").read_text())
            if not r.get("_shown"):
                print(f"\n{B}run finished: {r['verdict']}{X} · sign-offs {r['signoffs']} · commits {r['commits'] or '-'}")
                r["_shown"] = True; (run / "report.json").write_text(json.dumps(r, indent=1))
        time.sleep(0.25)


if __name__ == "__main__":
    try: main()
    except KeyboardInterrupt: pass
