"""Offline tests for run_batch.py: mock results and a fake ingest. No model, no API, no cost. Run: python triage/test_run_batch.py"""
import csv, json, sys, tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import run_batch as rb
from make_mock_results import make
from models import Evidence, RuleResult
from policy import load_policy

passed = failed = 0
def check(name, got, want):
    global passed, failed
    if got == want: passed += 1
    else: failed += 1; print(f"FAIL {name}: got {got!r}, want {want!r}")
def has(name, text, *bits):
    global passed, failed
    miss = [b for b in bits if b not in text]
    if not miss: passed += 1
    else: failed += 1; print(f"FAIL {name}: {miss} not in {text!r}")

pol = load_policy()

# ---- outcome codes: exactly the four the brief's CSV allows
check("codes", rb.CODE, {"Auto-decline": "auto_decline", "Request more info": "request_more_info", "Refer: standard review": "refer_standard", "Refer: senior review": "refer_senior"})

# ---- one row per outcome, reason built from the result's own evidence
dec = make("UP_aaaa1111", "Auto-decline")
dec = dec.model_copy(update={"drafts": dec.drafts.model_copy(update={"decline_sentences": ["Declined: annual revenue of £140,000 is below the £150,000 minimum (UP_aaaa1111/accounts.pdf, page 2)."]})})
r = rb.row_from_result("PACK-01", dec, pol)
check("decline row keys", list(r), ["pack_id", "outcome", "confidence", "reason"])
check("decline code", (r["pack_id"], r["outcome"], r["confidence"]), ("PACK-01", "auto_decline", "medium"))
has("decline reason", r["reason"], "£140,000", "£150,000", "accounts.pdf, page 2")
check("decline reason: no upload id, no 'Declined:' prefix", ("UP_aaaa1111" in r["reason"], r["reason"].startswith("Declined")), (False, False))

req = rb.row_from_result("PACK-02", make("UP_aaaa1111", "Request more info"), pol)
check("request code", req["outcome"], "request_more_info")
has("request reason", req["reason"], "bank statements")
check("request reason: unrelated unknown check not listed", "UK limited company" in req["reason"], False)

# request-more-info: list only the checks that need the document being requested (PACK-01: undated bankruptcy entry is a different cause)
rq = make("UP_aaaa1111", "Request more info")
rq = rq.model_copy(update={"drafts": rq.drafts.model_copy(update={"request_list": ["Please provide the bank statements."]}),
    "hard_rules": [RuleResult(rule_id="director_history", kind="hard", status="unknown", note="a bankruptcy or disqualification has no readable date"),
                   RuleResult(rule_id="average_balance", kind="hard", status="unknown", note="fewer than 3 month-end balances")], "soft_rules": []})
r = rb.row_from_result("PACK-01", rq, pol)
has("request reason lists the check that needs the document", r["reason"], "Average month-end balance")
check("request reason leaves out the check with another cause", "Director bankruptcy" in r["reason"], False)
# a low-confidence row says why
lw = make("UP_aaaa1111", "Refer: standard review").model_copy(update={"confidence": "low", "confidence_reasons": ["extraction stayed inconsistent for: bank statements"]})
r = rb.row_from_result("PACK-13", lw, pol)
has("low confidence reason explains", r["reason"], "Confidence is low", "bank statements")
check("medium confidence adds no note", "Confidence is" in rb.row_from_result("X", make("UP_aaaa1111", "Refer: standard review"), pol)["reason"], False)

std = rb.row_from_result("PACK-03", make("UP_aaaa1111", "Refer: standard review"), pol)
check("standard code", std["outcome"], "refer_standard")
has("standard reason", std["reason"], "Standard review", "Annual revenue minimum", "£558,000", "accounts.pdf, page 2")

# JSON evidence has no page: the template's 'page unknown' must not reach the CSV
dj = dec.model_copy(update={"drafts": dec.drafts.model_copy(update={"decline_sentences": ["Declined: unsatisfied CCJs totalling £12,400 in the last 12 months exceed the £5,000 limit (UP_aaaa1111/credit_report.json, page unknown)."]})})
r = rb.row_from_result("PACK-03", dj, pol)
has("json decline reason", r["reason"], "£12,400", "credit_report.json)")
check("json decline reason: no 'page unknown'", "page unknown" in r["reason"], False)

# senior by amount
sen = make("UP_aaaa1111", "Refer: senior review")
sen_amt = sen.model_copy(update={"audit": {**sen.audit, "amount_over_limit": True}, "amount_requested": "£100,001"})
r = rb.row_from_result("PACK-04", sen_amt, pol)
check("senior code", r["outcome"], "refer_senior")
has("senior amount reason", r["reason"], "£100,001", "£100,000", "application_form.json")
# senior by contradiction beats amount (same order as routing)
ev = Evidence(document="UP_aaaa1111/accounts.pdf", page=2, quote="x", page_check="confirmed")
con = RuleResult(rule_id="accounts_bank_mismatch", kind="contradiction", status="fail", value="80.0% apart", threshold="25%", evidence=[ev])
r = rb.row_from_result("PACK-05", sen_amt.model_copy(update={"contradictions": [con]}), pol)
has("senior contradiction reason", r["reason"], "contradiction", "Accounts vs bank comparison", "80.0% apart", "accounts.pdf, page 2")
# senior by two soft flags
soft = [RuleResult(rule_id="other_lenders", kind="soft", status="fail", value="4 lenders", threshold="3", evidence=[ev]),
        RuleResult(rule_id="hmrc_overdue", kind="soft", status="fail", value="6 items", threshold="1", evidence=[ev])]
r = rb.row_from_result("PACK-06", sen.model_copy(update={"soft_rules": soft}), pol)
has("senior soft reason", r["reason"], "Other lenders: 4 lenders against 3", "HMRC arrears evidence")

# ---- a pack with no decision never becomes a decline
nd = rb.row_no_decision("PACK-07", "error: KeyError: 'x'")
check("no-decision row", (nd["outcome"], nd["confidence"]), ("refer_standard", "low"))
has("no-decision reason", nd["reason"], "No decision was made", "human reviewer")

with tempfile.TemporaryDirectory() as t:
    t = Path(t)
    # ---- csv file: header, utf-8-sig (pound sign survives), one row per pack
    rb.write_csv(t / "o" / "results.csv", [r, nd])
    raw = (t / "o" / "results.csv").read_bytes()
    check("csv has BOM for Excel", raw[:3], b"\xef\xbb\xbf")
    rows = list(csv.DictReader(open(t / "o" / "results.csv", encoding="utf-8-sig")))
    check("csv header + rows", (list(rows[0]), len(rows)), (["pack_id", "outcome", "confidence", "reason"], 2))
    check("csv values only from the four codes", {x["outcome"] for x in rows} <= set(rb.CODE.values()), True)

    # ---- run_folder with a fake ingest (no model): 3 packs, one ok-decline, one ok-standard, one error
    root = t / "new_packs"
    for n in ("PACK-01", "PACK-02", "PACK-03"):
        (root / n).mkdir(parents=True); (root / n / "a.json").write_text("{}")
    outs = {"PACK-01": ("ok", make("UP_1", "Auto-decline")), "PACK-02": ("ok", make("UP_2", "Refer: standard review")), "PACK-03": ("error", None)}
    seen = []
    def fake_ingest(files, live=False, confirm_synthetic=False, cap=40, **k):
        name = Path(files[0]).parent.name; seen.append((name, live, confirm_synthetic, cap)); st, res = outs[name]
        base = {"pack": "UP_" + name[-1], "cap": cap, "plan": {"total": 10}}
        if not live: return {**base, "status": "dry_run"}
        if st == "ok": return {**base, "status": "ok", "run": {"result": res}, "calls": 10, "tokens_in": 1, "tokens_out": 1, "cap_reached": False}
        return {**base, "status": "error", "run": {"error": "KeyError: 'amount_requested'"}, "calls": 4, "tokens_in": 1, "tokens_out": 1, "cap_reached": False}
    real_i, real_r = rb.ingest, rb.report
    rb.ingest, rb.report = fake_ingest, lambda r: None
    try:
        log = []
        rows, mp = rb.run_folder(root, t / "plan", live=False, say=log.append)
        check("plan only: nothing written but mapping", ((t / "plan" / "results.csv").exists(), (t / "plan" / "mapping.csv").exists()), (False, True))
        check("plan only: ingest called with live=False", all(not s[1] for s in seen), True)
        has("plan only: total printed", log[-1], "PLAN ONLY", "30 model calls", "3 packs")

        seen.clear()
        try:
            rb.run_folder(root, t / "noconf", live=True, confirm=False, say=log.append); refused = False
        except SystemExit as e:
            refused = "confirm-synthetic" in str(e)
        check("live without --confirm-synthetic: refused, nothing sent or written", (refused, not (t / "noconf").exists(), seen), (True, True, []))

        seen.clear(); log = []
        rows, mp = rb.run_folder(root, t / "live", live=True, confirm=True, cap=40, say=log.append)
        check("live: rows in folder order", [x["pack_id"] for x in rows], ["PACK-01", "PACK-02", "PACK-03"])
        check("live: outcomes", [x["outcome"] for x in rows], ["auto_decline", "refer_standard", "refer_standard"])
        check("live: error pack is low confidence, not a decline", (rows[2]["confidence"], "No decision" in rows[2]["reason"]), ("low", True))
        check("live: json per pack", sorted(p.name for p in (t / "live" / "json").iterdir()), ["PACK-01.json", "PACK-02.json", "PACK-03.json"])
        check("live: error json has no decision", json.load(open(t / "live" / "json" / "PACK-03.json"))["decision"], None)
        check("live: ok json is a valid full result", json.load(open(t / "live" / "json" / "PACK-01.json"))["outcome"], "Auto-decline")
        check("live: mapping", [(m["pack_id"], m["upload_id"], m["status"]) for m in mp], [("PACK-01", "UP_1", "ok"), ("PACK-02", "UP_2", "ok"), ("PACK-03", "UP_3", "error")])
        check("live: flags passed on", all(s[1] and s[2] and s[3] == 40 for s in seen), True)
        has("live: warns about no-decision pack", " ".join(log), "NO DECISION", "PACK-03")

        # batch call limit: stops, remaining packs get 'not run' rows (refer, low), never a decline
        log = []
        rows, mp = rb.run_folder(root, t / "lim", live=True, confirm=True, max_calls=10, say=log.append)
        check("limit: 3 rows still written", len(rows), 3)
        check("limit: unrun packs are refer/low", [(x["outcome"], x["confidence"]) for x in rows[1:]], [("refer_standard", "low")] * 2)
        check("limit: unrun status", [m["status"] for m in mp], ["ok", "not_run", "not_run"])
        has("limit: message", " ".join(log), "STOPPED", "batch limit")
    finally:
        rb.ingest, rb.report = real_i, real_r

    # ---- --saved mode: the 35 packs from saved results, no model
    data = t / "data"; data.mkdir()
    (data / "packs_master.csv").write_text("pack_id,expected_outcome\nDC01,Decline\nST01,Standard\nRI01,Request info\n", encoding="utf-8")
    rd = t / "res"; rd.mkdir()
    (rd / "DC01.json").write_text(make("DC01", "Auto-decline").model_dump_json(), encoding="utf-8")
    (rd / "ST01.json").write_text(make("ST01", "Refer: standard review").model_dump_json(), encoding="utf-8")
    log = []
    rows, missing = rb.run_saved(data, t / "s", results_dir=rd, say=log.append)
    check("saved: rows", [(x["pack_id"], x["outcome"]) for x in rows], [("DC01", "auto_decline"), ("ST01", "refer_standard"), ("RI01", "refer_standard")])
    check("saved: missing listed, never a decline", (missing, rows[2]["confidence"]), (["RI01"], "low"))
    check("saved: file written", (t / "s" / "results_35.csv").exists(), True)

print(f"run_batch tests: {passed} passed, {failed} failed (offline; mock results and a fake ingest; not run on the API)")
sys.exit(1 if failed else 0)