"""run the bank-line tagging (LIVE, uses the API, small cost) for every pack that has no saved tags yet.
CSV packs are read directly; PDF packs use the saved bank answer (replayed, free). Tag answers are saved to outputs/,
so after this the main run (run_packs.py) can replay them with no API calls.

Each pack's counts are compared with the answer key (data/extraction_truth/<pack>_bank.json) and printed."""
import json, sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import loader, bank_extract, bank_pdf, bank_tags

CHUNK = bank_tags.CHUNK


def statement_for(data: Path, pid: str, rp):
    d = data / "packs" / pid
    if (d / "bank_statements.csv").exists():
        return bank_extract.parse_csv(d / "bank_statements.csv"), None
    if (d / "bank_statements.pdf").exists():
        try:
            with loader.replaying(rp):
                rp.reset(pid, "bank")
                res = bank_pdf.extract_pdf(d / "bank_statements.pdf", pid)
        except loader.NeedsLive as e:
            return None, f"saved bank answer {e} not found"
        return (res["statement"], None) if res["status"] == "ok" else (None, f"bank reader status {res['status']}")
    return None, "no bank statement file"


if __name__ == "__main__":
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    data = Path(args[0]) if args else Path("data")
    packs = args[1:] or sorted(p.name for p in (data / "packs").iterdir() if p.is_dir())
    dry, force = "--dry-run" in sys.argv, "--force" in sys.argv
    out = Path("outputs"); out.mkdir(exist_ok=True)
    rp, known = loader.Replay(out), bank_tags.load_lenders()
    calls = tokens_in = tokens_out = 0
    for pid in packs:
        if not force and (out / f"{pid}_tags_0_attempt1.json").exists():
            print(f"{pid}: tags already saved, skipped"); continue
        st, why = statement_for(data, pid, rp)
        if st is None:
            print(f"{pid}: skipped ({why})"); continue
        txns = [t.model_dump() for t in st.txns]
        descs = sorted({t["description"] for t in txns if bank_tags.taggable(t)})
        n_calls = (len(descs) + CHUNK - 1) // CHUNK
        if dry:
            print(f"{pid}: {len(descs)} distinct lines to tag, {n_calls} model call(s)"); calls += n_calls; continue
        tagmap, problems = bank_tags.tag_descriptions(descs, pack=pid)
        s = bank_tags.summarise(txns, tagmap, *known)
        for f in out.glob(f"{pid}_tags_*_attempt*.json"):
            u = json.load(open(f)).get("usage", {}); tokens_in += u.get("input_tokens", 0); tokens_out += u.get("output_tokens", 0)
        truth = json.load(open(data / "extraction_truth" / f"{pid}_bank.json"))
        errs = []
        if s["bounced_payments_in_last_90_days"] != truth["bounced_payments_in_last_90_days"]:
            errs.append(f"bounced got {s['bounced_payments_in_last_90_days']} key {truth['bounced_payments_in_last_90_days']}")
        if s["distinct_lenders"] != sorted(truth["distinct_lenders"]):
            errs.append(f"lenders got {s['distinct_lenders']} key {sorted(truth['distinct_lenders'])}")
        if sorted({e["description"] for e in s["hmrc_evidence"]}) != sorted(set(truth["hmrc_evidence"])):
            errs.append(f"hmrc got {[e['description'] for e in s['hmrc_evidence']]} key {truth['hmrc_evidence']}")
        json.dump(s, open(out / f"{pid}_tags_summary.json", "w"), indent=1)
        print(f"{pid}: lines={len(descs)} problems={problems} flags={s['flags']} -> {'MATCHES KEY' if not errs and not problems else 'DIFFERS FROM KEY: ' + '; '.join(errs)}")
    if dry:
        print(f"\nDRY RUN: {calls} model call(s) in total; nothing was sent.")
    else:
        print(f"\nTokens used by the saved tag answers of the packs run now (includes any earlier retries): in {tokens_in}, out {tokens_out}")