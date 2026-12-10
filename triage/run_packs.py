
import csv, json, sys
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from pydantic import ValidationError
from audit_log import log_run
from policy import load_policy
from models import Summary
from loader import load_pack
from llm_common import MODEL                   # (loader puts the extraction folder on the path)
from rules import evaluate
from routing import route
from figures import key_figures, company_identity, requested_amount
from model_steps import Steps, NeedsLive, run_sector, run_review
from second_read import run_second_reads, call_names

EXPECT = {"Standard": "Refer: standard review", "Decline": "Auto-decline", "Senior": "Refer: senior review", "Request info": "Request more info"}


def run_one(data: Path, pack: str, pol, out_dir="outputs", steps: Steps | None = None, progress=None):
    """progress(stage, state) is optional and only reports what is happening (state: start, done or skipped); it never changes a result."""
    steps = steps or Steps(out_dir, live=False)
    tick = progress or (lambda stage, state: None)
    ld = load_pack(data, pack, out_dir)
    if ld.needs_live:
        return {"pack": pack, "status": "needs_live", "needs_live": ld.needs_live}
    f = ld.facts
    try:
        tick("sector", "start")
        f.sector, sector_audit = run_sector(pack, f, pol, steps)          # model reads the description twice; Python combines
        tick("sector", "done")
        if f.sector.status == "yes":                                      # both reads agreed, so this counts as a confirmed second read
            ld.state.second_read["excluded_sector"] = "agree"
        tick("rules", "start")
        results = evaluate(f, pol)
        tick("rules", "done")
        tick("second", "start")
        sr, sr_audit = run_second_reads(pack, f, pol, results["hard"], data, steps)   # re-read scan-only failures (decision B)
        tick("second", "done" if sr else "skipped")
        ld.state.second_read.update(sr)
        tick("route", "start")
        dec = route(f, results, ld.state, pol)                            # Python decides
        kfs = key_figures(f, pol)
        tick("route", "done")
        tick("summary", "start")
        summary, flags, review_audit = run_review(pack, f, pol, dec, kfs, steps)
        tick("summary", "done")
    except NeedsLive as e:
        return {"pack": pack, "status": "needs_live", "needs_live": [f"model step not saved: {e} (run with --live)"]}
    try:
        res = dec.to_pack_result(pack, pol, summary)
        res.key_figures = kfs
        for k, v in {**company_identity(f), **requested_amount(f)}.items():
            setattr(res, k, v)
        res.red_flags = res.red_flags + flags
    except ValidationError as e:     # a result the schema rejects is never routed as a decline: it goes to manual review
        return {"pack": pack, "status": "schema_rejected", "error": str(e)[:400]}
    res.audit.update({"model": MODEL, "mode": "live" if steps.live else "replay", "run_time": datetime.now(timezone.utc).isoformat(timespec="seconds"), "input_hashes": ld.hashes,
                      "notes": ld.notes, "reader_usage_when_saved": ld.usage,
                      "sector_check": sector_audit, "second_read": sr_audit, "review": review_audit,
                      "saved_answers_without_recorded_input": [n for n in steps.unverified if n.startswith(pack + "_")]})
    res_dir = Path(out_dir) / "results"; res_dir.mkdir(parents=True, exist_ok=True)
    (res_dir / f"{pack}.json").write_text(res.model_dump_json(indent=1), encoding="utf-8")
    return {"pack": pack, "status": "ok", "result": res, "notes": ld.notes}


if __name__ == "__main__":
    live = "--live" in sys.argv
    dry = "--dry-run" in sys.argv
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    data = Path(args[0]) if args else Path("data")
    packs = args[1:] or sorted(d.name for d in (data / "packs").iterdir() if d.is_dir())
    pol = load_policy()
    expected = {r["pack_id"]: EXPECT[r["expected_outcome"]] for r in csv.DictReader(open(data / "packs_master.csv", encoding="utf-8-sig"))}
    rows, n_ok = [], 0
    steps = Steps("outputs", live=live)
    if dry:                                   # count the model answers not yet saved; no API call, no cost
        have = lambda n: (Path("outputs") / f"{n}.json").exists()
        todo = [f"{p}_{n}" for p in packs for n in ("sector_1", "sector_2", "review_1") if not have(f"{p}_{n}")]
        for p in packs:                           # second reads: needs the pack loaded and its rules run (free, replay only)
            ld = load_pack(data, p, "outputs")
            if ld.needs_live: continue
            try:
                ld.facts.sector, _ = run_sector(p, ld.facts, pol, Steps("outputs", live=False))
            except NeedsLive:
                continue
            todo += [n for n in call_names(p, ld.facts, pol, evaluate(ld.facts, pol)["hard"], data) if not have(n)]
        print(f"{len(todo)} model call(s) would be made with --live (sector_1, sector_2, review_1 per pack, plus any second reads of scan-only failures):")
        print(*todo, sep="\n"); sys.exit(0)
    print(f"policy {pol.policy_version} {pol.policy_hash}\n")
    for pid in packs:
        r = run_one(data, pid, pol, "outputs", steps)
        log_run("outputs", "test pack live run" if live else "test pack replay", pid, r["status"], r.get("result"),
                note=None if r["status"] == "ok" else str(r.get("needs_live") or r.get("error") or "")[:300])
        if r["status"] != "ok":
            print(f"{pid}: {r['status'].upper()}: {r.get('needs_live') or r.get('error')}")
            rows.append((pid, expected.get(pid), r["status"], "", False)); continue
        res = r["result"]; n_ok += 1
        want = expected.get(pid)
        rows.append((pid, want, res.outcome, res.confidence, res.outcome == want))
        print(f"{pid}: expected {want} | agent {res.outcome} ({res.confidence}) | soft flags {res.soft_flags or 'none'}")
        if res.outcome == "Auto-decline": print("     ", *res.drafts.decline_sentences)
        if res.outcome == "Request more info": print("     ", *res.drafts.request_list)
        for x in res.not_assessed: print("      not assessed:", x)
        for rid, a in res.audit.get("second_read", {}).items(): print(f"      second read of {rid}: {a['verdict']}" + (f" ({a['why']})" if a.get("why") else ""))
        print("      summary (%s, number check %s): %s" % (res.summary.source, res.summary.figure_check, res.summary.text))
        for fl in res.red_flags: print("      red flag [%s]: %s" % (fl.source, fl.text))
    done = [x for x in rows if x[2] not in ("needs_live", "schema_rejected")]
    match = sum(1 for x in done if x[4])
    false_decline = [x[0] for x in done if x[2] == "Auto-decline" and x[1] != "Auto-decline"]
    print(f"\nPREVIEW: {len(done)} of {len(rows)} packs ran; {match} of {len(done)} match the expected outcome")
    print(f"auto-declines where the key says otherwise (false declines): {false_decline or 'none'}")
    if live: print(f"live model calls this run: {steps.calls}; tokens in {steps.tokens_in}, out {steps.tokens_out}")
    print("not run:", [(x[0], x[2]) for x in rows if x[2] in ("needs_live", "schema_rejected")] or "none")