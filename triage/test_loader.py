
import json, sys, tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from policy import load_policy
import loader, run_packs, rules
from facts import Facts
from models import Evidence
from routing import PackState

DATA, pol = Path("data"), load_policy()
passed = failed = 0


def check(name, got, want):
    global passed, failed
    if got == want:
        passed += 1
    else:
        failed += 1
        print(f"FAIL: {name}: got {got!r}, wanted {want!r}")


# ---------------------------------------------------------------- MOCK saved answers for ST01 (written into a temp folder)
def mock_outputs(out: Path, bank_tags=True):
    def save(name, raw): json.dump({"raw": raw, "usage": {"input_tokens": 0, "output_tokens": 0}}, open(out / f"{name}.json", "w"))
    C = lambda t, p, q: {"text": t, "page": p, "quote": q}
    E = lambda v, p, q: {"value": v, "page": p, "quote": q}
    save("ST01_ch_attempt1", {"readable": True, "company_name": C("Harbour Lane Kitchens Ltd", 1, "Harbour Lane Kitchens Ltd"),
         "company_number": C("SY100001", 1, "SY100001"), "legal_form": C("Private limited company", 1, "Private limited company"),
         "registered_in": C("United Kingdom", 1, "United Kingdom"), "company_status": C("Active", 1, "Company status Active"),
         "incorporation_date": C("2021-11-16", 1, "Date of incorporation 16 November 2021"),
         "directors": [{"name": n, "role": "Director", "appointed": a, "status": "Current", "page": 1, "quote": f"{n} Director {d} Current"}
                       for n, a, d in [("Imran Okafor-Bell", "2021-11-16", "16 November 2021"), ("Tessa Marlowe", "2023-10-12", "12 October 2023"),
                                       ("Gareth Quill", "2024-05-08", "08 May 2024")]]})
    save("ST01_accounts_attempt1", {"readable": True, "accounts_type": "full", "period_start": "2025-04-01", "period_end": "2026-03-31",
         "turnover_current": E(558000, 2, "Turnover 558,000 535,000"), "turnover_prior": E(535000, 2, "Turnover 558,000 535,000"),
         "cost_of_sales_current": E(345960, 2, "Cost of sales 345,960 331,700"), "gross_profit_current": E(212040, 2, "Gross profit 212,040 203,300"),
         "profit_before_tax_current": E(50000, 2, "Profit before taxation 50,000 47,939"),
         "loans_within_1yr_current": E(19800, 3, "Bank loans due within one year 19,800 21,780"),
         "loans_after_1yr_current": E(29700, 3, "Bank loans due after more than one year 29,700 32,670"),
         "borrowings_note_total": E(49500, 3, "Note: total borrowings (bank loans) at period end: GBP 49,500")})
    save("ST01_credit_attempt1", {"readable": True, "report_date": "2026-11-16", "company_name": "Harbour Lane Kitchens Ltd", "company_number": "SY100001",
         "company_score": E(73, 1, "Company credit score: 73 / 100"),
         "director_scores": [{"name": n, "score": s, "page": 1, "quote": f"{n} {s}"} for n, s in [("Imran Okafor-Bell", 59), ("Tessa Marlowe", 69), ("Gareth Quill", 74)]],
         "defaults": C("None recorded", 1, "2. Defaults None recorded"),
         "ccj_statement": C("No CCJs recorded against the company or its directors.", 2, "No CCJs recorded against the company or its directors."),
         "ccjs": [], "director_checks": [{"director": n, "result_text": "None recorded", "page": 2, "quote": f"{n} None recorded"}
                                        for n in ("Imran Okafor-Bell", "Tessa Marlowe", "Gareth Quill")]})
    files = [{"file": f, "usage": {}, "name_type": f.rsplit(".", 1)[0], "flags": [], "type": f.rsplit(".", 1)[0], "status": "ok", "quote_check": "x"}
             for f in ["accounts.pdf", "application_form.json", "bank_statements.csv", "companies_house_record.pdf", "credit_report.pdf"]]
    found = {f["type"]: [f["file"]] for f in files}
    json.dump({"pack": "ST01", "files": files, "pack_level": {"found": found, "missing": [], "unreadable_files": [], "duplicates": {}, "flags": []}},
              open(out / "ST01_intake.json", "w"))
    if bank_tags:    # mock tagger: tags each distinct outgoing/zero-amount line with the old keyword rules
        from bank_extract import parse_csv
        from bank_tags import taggable, keyword_category
        txns = [t.model_dump() for t in parse_csv(DATA / "packs" / "ST01" / "bank_statements.csv").txns]
        descs = sorted({t["description"] for t in txns if taggable(t)})
        tags = []
        for i, d in enumerate(descs):
            c = keyword_category(d)
            tags.append({"i": i, "category": c, **({"lender_name": d.split(" - ", 1)[1].replace(" LOAN REPAYMENT", "")} if c == "lender_repayment" else {})})
        save("ST01_tags_0_attempt1", {"tags": tags})
    # mock stage-3e model answers (fake, written here): sector 'no' twice, and a summary with no numbers
    save("ST01_sector_1", {"status": "no"}); save("ST01_sector_2", {"status": "no"})
    save("ST01_review_1", {"summary": "A trading business; the rules routed it to standard review.", "red_flags": []})


with tempfile.TemporaryDirectory() as tmp:
    out = Path(tmp)
    mock_outputs(out)

    # --- 1. a full replay of ST01 from saved answers: no model, routed by the rules
    r = run_packs.run_one(DATA, "ST01", pol, out_dir=out)
    check("ST01 ran", r["status"], "ok")
    res = r["result"]
    check("ST01 outcome", res.outcome, "Refer: standard review")
    check("ST01 nothing left unassessed once the sector check is done", res.not_assessed, [])
    check("ST01 summary from model, number check passed", (res.summary.source, res.summary.figure_check), ("model", "passed"))
    check("ST01 key figure revenue", {k.name: k.value for k in res.key_figures}["revenue"], "£558,000")
    check("ST01 results file written", (out / "results" / "ST01.json").exists(), True)

    ld = loader.load_pack(DATA, "ST01", out)
    f = ld.facts
    check("facts: revenue", f.turnover_current.value, 558000.0)
    check("facts: revenue evidence page", (f.turnover_current.ev.document, f.turnover_current.ev.page, f.turnover_current.ev.page_check), ("ST01/accounts.pdf", 2, "confirmed"))
    check("facts: application is JSON, not applicable", f.application_date.ev.page_check, "not_applicable")
    check("facts: amount", f.amount_requested.value, 40000.0)
    check("facts: borrowings computed by Python", f.total_borrowings.value, 49500.0)
    check("facts: both loan lines kept as evidence", [(e.page, e.quote) for e in f.borrowing_lines],
          [(3, "Bank loans due within one year 19,800 21,780"), (3, "Bank loans due after more than one year 29,700 32,670")])
    check("facts: names from three sources", sorted(f.names), ["application", "companies_house", "credit_report"])
    check("facts: three directors", len(f.directors), 3)
    check("facts: month-end evidence has document and page", all(e.document == "ST01/bank_statements.csv" and e.page == 1 for e in f.month_end_evidence.values()), True)
    check("facts: bank tags usable", f.bank_tags_ok, True)
    check("state: no scans, nothing missing", (ld.state.scan_documents, ld.state.missing_documents, ld.state.accounts_years, ld.state.bank_months), ([], [], 2, 6))
    check("file hashes recorded", sorted(ld.hashes), ["accounts.pdf", "application_form.json", "bank_statements.csv", "companies_house_record.pdf", "credit_report.pdf"])

    # --- 2. a missing saved answer stops with 'needs a live run' and is never guessed
    (out / "ST01_accounts_attempt1.json").rename(out / "moved.json")
    r = run_packs.run_one(DATA, "ST01", pol, out_dir=out)
    check("missing saved accounts -> needs live", (r["status"], any("accounts" in x for x in r["needs_live"])), ("needs_live", True))
    (out / "moved.json").rename(out / "ST01_accounts_attempt1.json")
    (out / "ST01_tags_0_attempt1.json").rename(out / "moved.json")
    r = run_packs.run_one(DATA, "ST01", pol, out_dir=out)
    check("missing saved tags -> needs live", (r["status"], any("tagging" in x for x in r["needs_live"])), ("needs_live", True))
    (out / "moved.json").rename(out / "ST01_tags_0_attempt1.json")
    check("missing intake file -> needs live", run_packs.run_one(DATA, "NOPACK", pol, out_dir=out)["status"], "needs_live")

    # --- 3. an unreadable bank statement (named in intake) -> Request more info with the 'clearer copy' line, bank rules not assessed
    it = json.load(open(out / "ST01_intake.json"))
    it["files"] = [x for x in it["files"] if x["type"] != "bank_statements"] + [{"file": "bank_statements.csv", "name_type": "bank_statements", "type": None, "status": "unreadable", "flags": [], "usage": {}}]
    del it["pack_level"]["found"]["bank_statements"]; it["pack_level"]["missing"] = ["bank_statements"]; it["pack_level"]["unreadable_files"] = ["bank_statements.csv"]
    json.dump(it, open(out / "ST01_intake.json", "w"))
    r = run_packs.run_one(DATA, "ST01", pol, out_dir=out)
    check("unreadable bank -> Request more info", r["result"].outcome, "Request more info")
    check("unreadable bank -> clearer copy requested", r["result"].drafts.request_list, ["Please provide a clearer copy of the bank statements; the file we received could not be read."])
    check("unreadable bank -> bank rules not assessed", {x["rule_id"] for x in map(lambda y: y.model_dump(), r["result"].soft_rules) if x["status"] == "unknown"} >= {"returned_payments", "other_lenders", "hmrc_overdue"}, True)
    check("unreadable bank -> confidence high (decision 45)", r["result"].confidence, "high")

# --- 4. scan detection reads the PDF itself, never the file name
check("digital PDF", loader.text_layer(DATA / "packs" / "ST01" / "accounts.pdf"), "digital")
check("scanned PDF", loader.text_layer(DATA / "packs" / "DC09" / "bank_statements.pdf"), "scan")
check("CSV is not applicable", loader.text_layer(DATA / "packs" / "ST01" / "bank_statements.csv"), "not_applicable")
check("page check labels", [loader.page_check_for(x) for x in ("digital", "scan", "mixed", "not_applicable")], ["confirmed", "not_checkable_scan", "not_checkable_scan", "not_applicable"])

# --- 5. pack state from intake and reader results (pure function)
def intake(missing=(), found=None, files=()):
    return {"pack_level": {"found": found or {}, "missing": list(missing), "unreadable_files": [], "duplicates": {}, "flags": []}, "files": list(files)}


class Obj:      # tiny stand-in for the facts the state builder reads
    pass


def facts_with(cur, pri):
    f = Facts(); f.turnover_current.value = cur; f.turnover_prior.value = pri
    return f


ok_acc = {"accounts": {"status": "ok"}}
st = loader.build_state(intake(), ok_acc, {}, facts_with(180000.0, None), None, [])
check("one year of accounts (RI05-like)", (st.accounts_years, st.accounts_have_revenue_line), (1, True))
st = loader.build_state(intake(), ok_acc, {}, facts_with(None, None), None, [])
check("abridged, no revenue line (RI06-like)", (st.accounts_years, st.accounts_have_revenue_line), (None, False))
st = loader.build_state(intake(), ok_acc, {}, facts_with(558000.0, 535000.0), None, [])
check("two years of accounts", st.accounts_years, 2)
st = loader.build_state(intake(missing=["bank_statements", "credit_report"], files=[{"file": "b.pdf", "name_type": "bank_statements", "status": "unreadable"}]), {}, {}, Facts(), None, [])
check("unreadable file is not also 'missing'", (st.missing_documents, st.unreadable_documents), (["credit_report"], ["bank_statements"]))
st = loader.build_state(intake(), {"credit_report": {"status": "inconsistent"}, "accounts": {"status": "unreadable"}}, {}, Facts(), None, [])
check("reader inconsistent / unreadable", (st.inconsistent_documents, st.unreadable_documents), (["credit_report"], ["accounts"]))
st = loader.build_state(intake(), {"accounts": {"status": "ok", "attempts": 2}}, {"accounts": "scan", "bank_statements": "mixed", "credit_report": "digital"}, facts_with(1.0, 1.0), None, [])
check("scans (scan and mixed) and retries", (st.scan_documents, st.retried_documents), (["accounts", "bank_statements"], ["accounts"]))
st = loader.build_state(intake(), {}, {}, Facts(), {"flags": ["model says returned_payment but keyword rule says none: 'X'"]}, [])
check("tag disagreement", st.bank_tags_disagree, True)
st = loader.build_state(intake(), {}, {}, Facts(), {"flags": ["lender 'Foo' is not in the known-lender list (counted; human to confirm)"]}, [])
check("unlisted lender", (st.unlisted_lender, st.bank_tags_disagree), (True, False))
st = loader.build_state(intake(), {}, {}, Facts(), {"flags": ["3 outgoing lines could not be tagged (counts may be understated)"]}, [])
check("untagged lines count as uncertain tagging", st.bank_tags_disagree, True)

# --- 6. bank-derived soft rules are 'not assessed' (never 'pass') when the bank data is unusable
f = Facts(bank_tags_ok=False)
check("no bank data -> three soft rules unknown", [rules.returned_payments(f, pol).status, rules.other_lenders(f, pol).status, rules.hmrc_overdue(f, pol).status], ["unknown"] * 3)
check("default Facts still pass (bank_tags_ok defaults True)", rules.returned_payments(Facts(), pol).status, "pass")

# --- 7. live mode is not built yet and says so
try:
    loader.load_pack(DATA, "ST01", mode="live"); check("live mode refuses", True, False)
except NotImplementedError:
    check("live mode refuses", True, True)

# --- 8. stamps (decision 43): replay refuses a saved answer made with another prompt or model; legacy answers are accepted
from facts import sector_text
import tempfile as _tf, llm_common, bank_tags as _bt
with _tf.TemporaryDirectory() as _d:
    _o = Path(_d)
    _w = lambda n, u: json.dump({"raw": {"tags": []}, "usage": u}, open(_o / f"{n}.json", "w"))
    _w("P_tags_0_attempt1", llm_common.stamp(_bt.TOOL, _bt.PROMPT)); _w("P_tags_1_attempt1", {"model": "other", "prompt_hash": "0"}); _w("P_tags_2_attempt1", {"input_tokens": 1})
    _rp = loader.Replay(_o)
    def _try(n):
        try: _rp.load_tags(n); return "used"
        except loader.NeedsLive: return "refused"
    check("replay: current stamp used, stale refused, legacy used", [_try(f"P_tags_{i}_attempt1") for i in range(3)], ["used", "refused", "used"])

# --- 9. a pack whose Companies House and credit documents are JSON, whose form has a different amount field name and no business description
#        (synthetic fixture triage/fixtures/pack02; MOCK saved answers for the accounts, the tags and the summary are written here)
import shutil
FX = Path(__file__).resolve().parent / "fixtures" / "pack02"
with tempfile.TemporaryDirectory() as tmp2:
    o2 = Path(tmp2)
    def save2(name, raw): json.dump({"raw": raw, "usage": {"input_tokens": 0, "output_tokens": 0}}, open(o2 / f"{name}.json", "w"))
    E2 = lambda v, p, q: {"value": v, "page": p, "quote": q}
    save2("PK02_accounts_attempt1", {"readable": True, "accounts_type": "full", "period_start": "2025-06-01", "period_end": "2026-05-31",
          "turnover_current": E2(480000, 1, "Turnover 480,000 402,000"), "turnover_prior": E2(402000, 1, "Turnover 480,000 402,000"),
          "cost_of_sales_current": E2(278400, 1, "Cost of sales (278,400) (233,160)"), "gross_profit_current": E2(201600, 1, "Gross profit 201,600 168,840")})
    names = ["accounts.pdf", "application.json", "bank_statement.csv", "companies_house.json", "credit_report.json"]
    types = ["accounts", "application_form", "bank_statements", "companies_house_record", "credit_report"]
    files = [{"file": n, "usage": {}, "name_type": None, "flags": [], "type": t, "status": "ok", "quote_check": "x"} for n, t in zip(names, types)]
    json.dump({"pack": "PK02", "files": files, "pack_level": {"found": {t: [n] for n, t in zip(names, types)}, "missing": [], "unreadable_files": [], "duplicates": {}, "flags": []}},
              open(o2 / "PK02_intake.json", "w"))
    from bank_extract import parse_csv
    from bank_tags import taggable, keyword_category
    ds = sorted({t["description"] for t in (x.model_dump() for x in parse_csv(FX / "packs" / "PK02" / "bank_statement.csv").txns) if taggable(t)})
    save2("PK02_tags_0_attempt1", {"tags": [{"i": i, "category": keyword_category(d)} for i, d in enumerate(ds)]})
    save2("PK02_sector_1", {"status": "no"}); save2("PK02_sector_2", {"status": "no"})        # MOCK sector reads of the Companies House SIC description
    save2("PK02_review_1", {"summary": "A groundworks company asking for a loan; the rules routed it to a person.", "red_flags": []})
    r2 = run_packs.run_one(FX, "PK02", pol, out_dir=o2)
    check("PK02 ran (no crash)", r2["status"], "ok")
    res2 = r2["result"]
    f2 = loader.load_pack(FX, "PK02", o2).facts
    check("PK02 amount read from amount_requested_gbp", (f2.amount_requested.value, f2.amount_requested.ev.quote), (30000.0, '"amount_requested_gbp": 30000'))
    check("PK02 no business description: recorded as missing", f2.business_description.value, None)
    check("PK02 SIC description read from the Companies House JSON, with evidence", (f2.sic_description.value, f2.sic_description.ev.quote), ("Site preparation", '"sic_descriptions": ["Site preparation"]'))
    check("PK02 sector text falls back to the Companies House record", (sector_text(f2)[0], sector_text(f2)[2]), ("Site preparation", "Companies House record"))
    check("PK02 legal form and place translated for the rules", (f2.legal_form.value, f2.registered_in.value), ("Private limited company", "England and Wales"))
    check("PK02 company evidence is the JSON field, no page", (f2.company_status.value, f2.company_status.ev.page, f2.company_status.ev.quote), ("active", None, '"company_status": "active"'))
    check("PK02 two current directors", [(d.status) for d in f2.directors], ["Current", "Current"])
    check("PK02 company CCJ read", [(c.is_company, c.amount, c.status) for c in f2.ccjs], [(True, 1800.0, "unsatisfied")])
    check("PK02 company score", f2.company_credit_score.value, 63.0)
    rule = {x.rule_id: x.status for x in res2.hard_rules}
    check("PK02 uk_company passes", rule["uk_company"], "pass")
    check("PK02 sector checked from the SIC description (mock reads say no)", rule["excluded_sector"], "pass")
    check("PK02 the result says the text came from the Companies House record", [x.value for x in res2.hard_rules if x.rule_id == "excluded_sector"], ["not an excluded sector (read from the Companies House record)"])
    check("PK02 not an auto-decline", res2.outcome != "Auto-decline", True)
    check("PK02 amount shown on the result", res2.amount_requested, "£30,000")
    check("PK02 company name from the JSON record", res2.company_name, "Ridgeway Groundworks Ltd")
    # the form comes first: a description on the form is used even when the Companies House record has one
    from facts import Facts as _F, Fv as _Fv, Evidence as _E
    _both = _F(business_description=_Fv(value="Florist", ev=_E(document="d", quote="q")), sic_description=_Fv(value="Site preparation", ev=_E(document="c", quote="q")))
    check("form description wins over the SIC description", sector_text(_both)[::2], ("Florist", "application form"))
    check("neither: nothing to read", sector_text(_F())[0], None)
    # a form with no amount at all is missing, not an error
    import application_form as _af
    _t = Path(tmp2) / "p" / "X"; _t.mkdir(parents=True); json.dump({"company_name": "A Ltd"}, open(_t / "application.json", "w"))
    _r = _af.read_json(_t / "application.json", "X")
    check("form with no amount: missing, no crash", (_r["amount_requested"]["value"], _r["company_name"]["text"]), (None, "A Ltd"))
    # a credit file with no CCJ section is not treated as 'no CCJs'
    import json_readers as _jr
    json.dump({"company": {"name": "A Ltd", "score": 50}, "directors": []}, open(_t / "credit_report.json", "w"))
    check("credit JSON with no CCJ section: not ok", _jr.read_credit_json(_t / "credit_report.json", "X")["status"], "inconsistent")

print(f"loader tests: {passed} passed, {failed} failed (offline; mock saved answers; not run on the API)")
sys.exit(1 if failed else 0)