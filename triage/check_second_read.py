"""Agreement check for the second read: does the blind re-read of a scanned page give the SAME figure as the first read?
It covers every scanned deciding page for the three re-readable rules (revenue, CCJs, month-end balances), whether the rule passes or fails.
Answers already saved by run_packs.py are reused (free). Missing ones need --live. --dry-run lists them without calling the API.
Run from the lenkie_agent folder:   python triage/check_second_read.py data [--dry-run] [--live] [PACKS]"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from policy import load_policy
from loader import load_pack
from rules import evaluate
from model_steps import Steps, NeedsLive, run_sector
import second_read as sr

live, dry = "--live" in sys.argv, "--dry-run" in sys.argv
args = [a for a in sys.argv[1:] if not a.startswith("--")]
data = Path(args[0]) if args else Path("data")
packs = args[1:] or sorted(d.name for d in (data / "packs").iterdir() if d.is_dir())
pol, steps = load_policy(), Steps("outputs", live=live and not dry)
rows, todo = [], []
for p in packs:
    ld = load_pack(data, p, "outputs")
    if ld.needs_live:
        continue
    try:
        ld.facts.sector, _ = run_sector(p, ld.facts, pol, Steps("outputs", live=False))
    except NeedsLive:
        continue
    hard = evaluate(ld.facts, pol)["hard"]
    if dry:
        todo += [c["name"] for calls, _ in sr.plan(p, ld.facts, pol, hard, data, False, ("pass", "fail")).values() if calls for c in calls
                 if not (Path("outputs") / f"{c['name']}.json").exists()]
        continue
    try:
        v, au = sr.run_second_reads(p, ld.facts, pol, hard, data, steps, require_fail=False, rule_status=("pass", "fail"))
    except NeedsLive as e:
        print(f"{p}: needs a live run ({e}); use --live"); continue
    status = {r.rule_id: r.status for r in hard}
    for rid, a in au.items():
        rows.append((p, rid, status[rid], a["verdict"], a.get("why", ""), a.get("first"), a.get("reread")))
if dry:
    print(f"{len(todo)} model call(s) would be made with --live:"); print(*todo, sep="\n"); sys.exit(0)
skipped = [r for r in rows if r[4] == "no re-read specification for this rule"]
rows = [r for r in rows if r not in skipped]          # rules with no re-read spec are never re-read; they are listed separately, not counted as disagreements
for p, rid, st, vd, why, first, re in rows:
    print(f"{p:5} {rid:20} rule {st:5} -> {vd:9} {why}" + ("" if vd == "agree" else f"\n        first read {first}\n        re-read    {re}"))
n = sum(1 for r in rows if r[3] == "agree")
print(f"\n{n} of {len(rows)} scanned re-reads agree with the first read")
print("not agreeing:", [(r[0], r[1]) for r in rows if r[3] != "agree"] or "none")
print(f"not re-read (scanned evidence but no re-read specification, so a failure there would stay a referral): {sorted({(r[0], r[1]) for r in skipped}) or 'none'}")
if live: print(f"live calls: {steps.calls}; tokens in {steps.tokens_in}, out {steps.tokens_out}")