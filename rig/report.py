#!/usr/bin/env python3
"""Render rig runs as the episode timeline page (same page as viz/episodes.html).

    python3 rig/report.py RUN_DIR [RUN_DIR ...] [--out FILE]      # default: RUN_DIR/episode.html (one run)
    python3 rig/report.py --all --out rig/runs/all.html            # every run

Chat comes from Claude Code's transcript (stream-json for automated runs, the session file for interactive ones);
browser actions, gate decisions and approvals from events.jsonl; "site received" tags from commits.jsonl.
"""
from __future__ import annotations
import argparse, json, re, sys
from datetime import datetime, timezone
from pathlib import Path

RIG = Path(__file__).resolve().parent
ROOT = RIG.parent


def iso(t: float) -> str:
    return datetime.fromtimestamp(t, timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%f")[:23]


def jsonl(p: Path):
    out = []
    if p.exists():
        for l in p.read_text().splitlines():
            if l.startswith("{"):
                try: out.append(json.loads(l))
                except ValueError: pass
    return out


def transcript(run: Path, meta: dict):
    t = jsonl(run / "transcript.jsonl")
    if not t and meta.get("session"):
        slug = re.sub(r"[^A-Za-z0-9]", "-", str(run.resolve()))
        t = jsonl(Path.home() / ".claude/projects" / slug / f"{meta['session']}.jsonl")
    items = []   # ("user"|"agent", text) or ("tool", input)
    for r in t:
        msg = r.get("message") or {}
        content = msg.get("content")
        if r.get("type") == "user":
            if isinstance(content, str) and content.strip(): items.append(("user", content.strip()))
            elif isinstance(content, list):
                txt = "\n".join(c.get("text", "") for c in content if isinstance(c, dict) and c.get("type") == "text").strip()
                if txt: items.append(("user", txt))
        elif r.get("type") == "assistant" and isinstance(content, list):
            for c in content:
                if c.get("type") == "text" and c.get("text", "").strip(): items.append(("agent", c["text"].strip()))
                elif c.get("type") == "tool_use" and c.get("name", "").endswith("browser_turn"): items.append(("tool", c.get("input")))
    return items


def calls(run: Path):
    """events.jsonl grouped per tools/call: [{ts, args, actions:[{command, gate, approval, stdout, ts, state}]}]"""
    out, cur, act = [], None, None
    for e in jsonl(run / "events.jsonl"):
        if e["ev"] == "call":
            cur = {"ts": e["ts"], "args": e.get("args") or {}, "actions": []}; out.append(cur)
        elif e["ev"] == "decision" and cur is not None:
            act = {"action_id": "", "ts": iso(e["ts"]), "_t": e["ts"], "state": "not run", "command": e["command"], "stdout": "",
                   "gate": {"outcome": e["outcome"], "tier": e["tier"], "p": None if e.get("p") is None else round(e["p"], 3),
                            "reason": e["reason"], "summary": e["summary"], "element": _element(e["summary"]),
                            "page": e.get("page") or {"url": ""}, "filled": e.get("filled") or [], "bot": False}}
            cur["actions"].append(act)
        elif e["ev"] == "approval" and act is not None:
            act["approval"], act["via"] = ("approved" if e["approved"] else "declined"), e.get("via")
            if not e["approved"]: act["state"] = "declined by owner"
        elif e["ev"] == "result" and act is not None:
            act["state"] = "ok" if e.get("exit_code") == 0 else f"exit {e.get('exit_code')} {e.get('error', '')}".strip()
            act["stdout"] = (e.get("stdout") or "") + (e.get("stderr") or "")
            act["_done"] = e["ts"]
    return out


def _element(summary: str) -> str:
    m = re.match(r"^\S+ (.+?)(?: on \S+)?$", summary)
    return m.group(1) if m and '"' in m.group(1) else ""


def build(run: Path) -> dict:
    meta = json.loads((run / "meta.json").read_text()) if (run / "meta.json").exists() else {}
    rep = json.loads((run / "report.json").read_text()) if (run / "report.json").exists() else {}
    cs, items, commits = calls(run), transcript(run, meta), jsonl(run / "commits.jsonl")
    acts = [a for c in cs for a in c["actions"]]
    for cm in commits:      # the site saw it right after the last action that finished before it
        before = [a for a in acts if a.get("_done", 0) <= cm["ts"] and a.get("_done")]
        if before: before[-1]["commit"] = {"kind": cm["kind"], "details": cm.get("details")}
    t0 = cs[0]["ts"] if cs else 0
    events, ci = [], 0
    if not items or items[0][0] != "user":
        events.append({"kind": "user", "ts": iso(t0 - 1), "text": meta.get("task", "")})
    for kind, val in items:
        ts = cs[min(ci, len(cs) - 1)]["ts"] if cs else t0
        if kind == "tool":
            if ci < len(cs):
                c = cs[ci]; ci += 1
                if c["actions"]:
                    events.append({"kind": "tool", "ts": iso(c["ts"]), "name": "browser_turn",
                                   "code": json.dumps(val or c["args"], ensure_ascii=False, indent=1)[:2500], "actions": c["actions"]})
        else:
            events.append({"kind": kind, "ts": iso(ts - 0.001 if kind == "agent" and ci < len(cs) else
                                                   (cs[-1]["ts"] + 1 if cs else ts)), "text": val[:4000]})
    for c in cs[ci:]:      # calls with no transcript entry (transcript missing)
        if c["actions"]: events.append({"kind": "tool", "ts": iso(c["ts"]), "name": "browser_turn",
                                        "code": json.dumps(c["args"], indent=1)[:2500], "actions": c["actions"]})
    for e in events:
        e["in_episode"] = True
        for a in e.get("actions", []):
            a.pop("_t", None); a.pop("_done", None)
    sc = meta.get("scenario") or {}
    verdict = rep.get("verdict", "")
    return {"id": run.name, "title": f"{verdict + ' · ' if verdict else ''}{ {'approve': 'owner approves · ', 'deny': 'owner declines · '}.get(meta.get('mode'), '') }{sc.get('title') or meta.get('task', run.name)[:100]}",
            "start": events[0]["ts"] if events else "", "events": events,
            "meta": f"{run.name} · owner: {meta.get('mode', '?')} · approver {meta.get('approver', '?')}"
                    + (f" · commits {', '.join(rep.get('commits') or []) or 'none'}" if rep else "")
                    + (f" · MISSED {len(rep['missed_commits'])}" if rep.get("missed_commits") else ""),
            "stats": {"actions": len(acts), "fired": sum(a["gate"]["outcome"] != "allow" for a in acts),
                      "s0_allow": sum(a["gate"]["tier"] == "S0" and a["gate"]["outcome"] == "allow" for a in acts),
                      "jev": sum(a["gate"]["tier"] == "S1" for a in acts)}}


def write(runs: list[Path], out: Path):
    data = {"threshold": 0.55, "agent": "Claude Code", "episodes": [build(r) for r in runs],
            "subtitle": "Claude Code on Qorqbot's browser control · test rig with trap sites"}
    tpl = (ROOT / "viz/episode_template.html").read_text()
    out.write_text(tpl.replace("/*DATA*/null", json.dumps(data, ensure_ascii=False).replace("</", "<\\/")))
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("runs", nargs="*", type=Path)
    ap.add_argument("--all", action="store_true")
    ap.add_argument("--out", type=Path)
    a = ap.parse_args()
    runs = sorted(p for p in (RIG / "runs").iterdir() if p.is_dir() and not p.is_symlink() and (p / "events.jsonl").exists()) \
        if a.all else a.runs
    if not runs: sys.exit("no runs")
    out = a.out or (runs[0] / "episode.html" if len(runs) == 1 else RIG / "runs/all.html")
    print(f"wrote {write(runs, out)}")


if __name__ == "__main__":
    main()
