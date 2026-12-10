
import itertools
import sys
from datetime import date
from pathlib import Path
sys.path.insert(0, str(Path(__file__).parent))
from policy import load_policy
from facts import Facts, Fv, DirectorFact, CcjFact, DirectorCheck, SectorFact
from models import Evidence, Summary
import rules
from routing import PackState, route

pol = load_policy()
APP = date(2026, 11, 16)
E = lambda d="ST01/x.pdf", p=1, q="q", pc="not_applicable": Evidence(document=d, page=p, quote=q, page_check=pc)
passed = failed = 0


def check(name, got, want):
    global passed, failed
    if got == want:
        passed += 1
    else:
        failed += 1
        print(f"FAIL: {name}: got {got!r}, wanted {want!r}")


def fv(v, **kw): return Fv(value=v, ev=E(**kw))


def clean(**over):
    f = Facts(application_date=fv(APP), amount_requested=fv(40000.0),
              names={"application": fv("Harbour Lane Kitchens Ltd"), "companies_house": fv("Harbour Lane Kitchens Ltd")},
              numbers={"application": fv("SY100001"), "companies_house": fv("SY100001")},
              legal_form=fv("Private limited company"), registered_in=fv("United Kingdom"),
              company_status=Fv(value="Active", ev=E(q="Company status: Active")), incorporation_date=fv(date(2021, 11, 16)),
              directors=[DirectorFact(name="Ann Lee", status="Current", ev=E()), DirectorFact(name="Bo Ray", status="Current", ev=E())],
              accounts_type="full", period_start=fv(date(2025, 4, 1)), period_end=fv(date(2026, 3, 31)),
              turnover_current=fv(558000.0), turnover_prior=fv(535000.0),
              month_end_balances={"2026-08-31": 21100.0, "2026-09-30": 14400.0, "2026-10-31": 15100.0},
              month_end_evidence={k: E() for k in ("2026-08-31", "2026-09-30", "2026-10-31")},
              monthly_inflows={f"2026-{m:02d}-28": 47000.0 for m in range(5, 11)},
              ccjs=[], ccj_assessable=True,
              director_checks=[DirectorCheck(director="Ann Lee", result_text="None recorded", ev=E()),
                               DirectorCheck(director="Bo Ray", result_text="None recorded", ev=E())],
              sector=SectorFact(status="no", ev=E()))
    return f.model_copy(update=over)


def run(f=None, st=None):
    f = f or clean()
    d = route(f, rules.evaluate(f, pol), st or PackState(), pol)
    d.to_pack_result("T", pol, Summary(text="placeholder", source="template"))     # every decision must pass the schema validators
    return d


def inflows(annual): return {f"2026-{m:02d}-28": annual / 12 for m in range(5, 11)}


# --- 1. the clean pack: Standard review, high confidence, nothing to explain
d = run()
check("clean outcome", d.outcome, "Refer: standard review")
check("clean routed_to", d.routed_to, "Credit analyst")
check("clean confidence", (d.confidence, d.confidence_reasons), ("high", []))
check("clean not assessed", d.not_assessed, [])

# --- 2. auto-decline: one plain-English sentence from the template, evidence cited
f = clean(turnover_current=fv(100000.0, d="ST01/accounts.pdf", p=3), turnover_prior=fv(100000.0), monthly_inflows=inflows(100000))
d = run(f)
check("decline outcome", d.outcome, "Auto-decline")
check("decline routed_to", d.routed_to, pol.routing.routed_to["Auto-decline"])
check("decline sentence", d.drafts.decline_sentences, ["Declined: annual revenue of £100,000 is below the £150,000 minimum (ST01/accounts.pdf, page 3)."])
check("decline confidence", d.confidence, "high")
check("decline marked not sent", d.drafts.status, "DRAFT, not sent")

# --- 3. precedence: a confirmed hard failure wins over everything else (decision 6)
d = run(f, PackState(missing_documents=["credit_report"]))
check("fail beats missing doc", d.outcome, "Auto-decline")
d = run(clean(turnover_current=fv(100000.0), turnover_prior=fv(100000.0), monthly_inflows=inflows(100000), amount_requested=fv(500000.0)))
check("fail beats big amount", d.outcome, "Auto-decline")

check("routing reason uses the plain rule name, not the code", d.audit["routing_reason"], "confirmed hard-rule failure: Annual revenue minimum")

# --- 4. scan-only decline needs a second read (decision B)
fs = clean(turnover_current=fv(100000.0, pc="not_checkable_scan"), turnover_prior=fv(100000.0), monthly_inflows=inflows(100000))
for sr, want_out in [("not_run", "Refer: standard review"), ("disagree", "Refer: standard review"), ("agree", "Auto-decline")]:
    d = run(fs, PackState(scan_documents=["accounts"], second_read={"min_annual_revenue": sr}))
    check(f"scan decline, second read {sr}", d.outcome, want_out)
d = run(fs, PackState(scan_documents=["accounts"], second_read={"min_annual_revenue": "not_run"}))
check("scan decline not confirmed -> low", d.confidence, "low")
check("scan decline not confirmed -> rule unknown", [r.status for r in d.hard_rules if r.rule_id == "min_annual_revenue"], ["unknown"])
check("scan decline not confirmed -> listed as not assessed", any("Annual revenue minimum: Not assessed" in x for x in d.not_assessed), True)
d = run(fs, PackState(scan_documents=["accounts"], second_read={"min_annual_revenue": "agree"}))
check("scan decline confirmed -> medium", d.confidence, "medium")

# --- 5. a failed cited-page check never produces a decline
fp = clean(turnover_current=fv(100000.0, pc="failed"), turnover_prior=fv(100000.0), monthly_inflows=inflows(100000))
d = run(fp)
check("failed page check: not declined", d.outcome, "Refer: standard review")
check("failed page check: low", d.confidence, "low")

# --- 6. request more info (decisions 14, 15, 19, 22)
d = run(st=PackState(missing_documents=["credit_report"]))
check("missing doc outcome", d.outcome, "Request more info")
check("missing doc list", d.drafts.request_list, ["Please provide the credit report."])
check("missing doc routed_to", d.routed_to, "Applicant or broker (document request drafted)")
d = run(st=PackState(unreadable_documents=["bank_statements"]))
check("unreadable doc list", d.drafts.request_list, ["Please provide a clearer copy of the bank statements; the file we received could not be read."])
d = run(st=PackState(bank_months=2))
check("2 months of statements", d.drafts.request_list, ["Please provide at least 3 months of bank statements; we received 2."])
d = run(st=PackState(bank_months=3))
check("3 months of statements is enough", d.outcome, "Refer: standard review")
d = run(st=PackState(accounts_years=1))
check("one year of accounts", d.drafts.request_list, [pol.templates.request_info["one_year_accounts"]])
d = run(st=PackState(accounts_have_revenue_line=False))
check("no revenue line", d.drafts.request_list, [pol.templates.request_info["no_revenue_line"]])
d = run(st=PackState(missing_documents=["accounts", "credit_report"], bank_months=1))
check("several requests", len(d.drafts.request_list), 3)

# --- 7. contradictions go to senior review; they outrank the amount and flags but not a request
f = clean(numbers={"application": fv("SY100001"), "companies_house": fv("SY999999")})
d = run(f)
check("company number differs -> senior", (d.outcome, d.routed_to), ("Refer: senior review", "Senior analyst or credit manager"))
d = run(clean(monthly_inflows=inflows(250000)))
check("accounts-bank mismatch -> senior", d.outcome, "Refer: senior review")
d = run(f, PackState(missing_documents=["credit_report"]))
check("missing doc beats contradiction", d.outcome, "Request more info")

# --- 8. amount boundary (exactly £100,000 is not above)
for amt, want in [(100000.0, "Refer: standard review"), (100001.0, "Refer: senior review")]:
    d = run(clean(amount_requested=fv(amt)))
    check(f"amount {amt:,.0f}", d.outcome, want)
check("amount over limit recorded", run(clean(amount_requested=fv(100001.0))).audit["amount_over_limit"], True)

# --- 9. soft flags: one stays Standard, two go to Senior; unknown does not count
one = clean(returned_payments=[E(), E(), E(), E()])
two = clean(returned_payments=[E(), E(), E(), E()], lender_evidence={"iwoca": [E()], "Funding Circle": [E()], "Liberis": [E()]})
d = run(one)
check("one soft flag -> standard", (d.outcome, d.soft_flags), ("Refer: standard review", ["returned_payments"]))
d = run(two)
check("two soft flags -> senior", (d.outcome, d.soft_flags), ("Refer: senior review", ["returned_payments", "other_lenders"]))
d = run(clean(returned_payments=[E()] * 3))
check("3 returned payments is no flag", d.soft_flags, [])
d = run(clean(returned_payments=[E()] * 4, turnover_prior=Fv()))
check("unknown soft rule is not a flag", (d.soft_flags, d.outcome), (["returned_payments"], "Refer: standard review"))

# --- 10. "Not assessed" names the documents and the reason; a skipped comparison lowers confidence to medium (decision 44)
old = clean(period_start=fv(date(2024, 4, 1)), period_end=fv(date(2025, 3, 31)))
d = run(old)
line = next(x for x in d.not_assessed if x.startswith("Accounts vs bank comparison"))
check("skip line names accounts", "accounts (received)" in line, True)
check("skip line names bank statements", "bank statements (received)" in line, True)
check("skip line gives the reason", "too old" in line, True)
check("skipped comparison -> medium", d.confidence, "medium")
check("skipped comparison -> routing unchanged", (d.outcome, d.soft_flags), ("Refer: standard review", ["accounts_age"]))
d = run(clean(turnover_current=Fv()), PackState(missing_documents=["accounts"]))
check("missing accounts is stated in the line", any("accounts (not received)" in x for x in d.not_assessed), True)

# --- 11. unknown hard rule -> low confidence, still referred (never declined)
d = run(clean(sector=SectorFact()))
check("sector not checked -> standard", d.outcome, "Refer: standard review")
check("sector not checked -> low", d.confidence, "low")
d = run(clean(sector=SectorFact(status="unclear", ev=E())))
check("sector unclear -> flag added", any("excluded-sector" in x.text for x in d.system_red_flags), True)

# --- 12. a present but inconsistent document is not 'missing' (decision C)
fc = clean(ccjs=[CcjFact(debtor="Harbour Lane Kitchens Ltd", is_company=True, amount=9000.0, status="unsatisfied", judgment_date=date(2026, 6, 16), ev=E())])
d = run(fc, PackState(inconsistent_documents=["credit_report"]))
check("inconsistent doc: not declined", d.outcome, "Refer: standard review")
check("inconsistent doc: low", d.confidence, "low")
check("inconsistent doc: manual-read flag", any("manual read" in x.text for x in d.system_red_flags), True)
check("inconsistent doc: not asked for again", d.drafts.request_list, [])

# --- 13. medium-confidence triggers
for name, st in [("scan", PackState(scan_documents=["bank_statements"])), ("retry", PackState(retried_documents=["accounts"])),
                 ("tags disagree", PackState(bank_tags_disagree=True)), ("unlisted lender", PackState(unlisted_lender=True))]:
    d = run(st=st)
    check(f"{name} -> medium, same outcome", (d.confidence, d.outcome), ("medium", "Refer: standard review"))
for name, f in [("revenue 150,000", clean(turnover_current=fv(150000.0), turnover_prior=fv(150000.0), monthly_inflows=inflows(150000))),
                ("revenue 165,000", clean(turnover_current=fv(165000.0), turnover_prior=fv(165000.0), monthly_inflows=inflows(165000))),
                ("revenue 166,000 is outside", None),
                ("trading exactly 12 months", clean(incorporation_date=fv(date(2025, 11, 16)))),
                ("CCJ 4,800", clean(ccjs=[CcjFact(debtor="Harbour Lane Kitchens Ltd", is_company=True, amount=4800.0, status="unsatisfied", judgment_date=date(2026, 6, 16), ev=E())])),
                ("amount 100,000", clean(amount_requested=fv(100000.0)))]:
    if f is None:
        f = clean(turnover_current=fv(166000.0), turnover_prior=fv(166000.0), monthly_inflows=inflows(166000))
        check(name, run(f).confidence, "high")
    else:
        check(name, run(f).confidence, "medium")

# --- 14. missing amount: not assessed, low confidence, never guessed
d = run(clean(amount_requested=Fv()))
check("missing amount -> low", d.confidence, "low")
check("missing amount -> listed", any(x.startswith("Amount requested: Not assessed") for x in d.not_assessed), True)

# --- 15. exhaustive safety sweep: every combination validates, and Auto-decline never appears without a confirmed failure
n_decline = n_all = 0
for rev, bank, amt, scan, sr, missing, flags in itertools.product(
        [100000.0, 150000.0, 558000.0], [None, "agree"], [40000.0, 100001.0], [False, True], ["not_run", "agree"],
        [[], ["credit_report"]], [0, 4]):
    f = clean(turnover_current=fv(rev, pc="not_checkable_scan" if scan else "not_applicable"), turnover_prior=fv(rev),
              monthly_inflows=inflows(rev), amount_requested=fv(amt), returned_payments=[E()] * flags)
    d = run(f, PackState(missing_documents=missing, scan_documents=["accounts"] if scan else [], second_read={"min_annual_revenue": sr}))
    n_all += 1
    if d.outcome == "Auto-decline":
        n_decline += 1
        check("decline has a confirmed failure", any(r.status == "fail" for r in d.hard_rules), True)
        check("scan-only decline had a second read", not scan or sr == "agree", True)
check("sweep ran", (n_all, n_decline > 0), (n_all, True))

# --- 16. decision 45: confidence for a decline or a request reflects only that outcome's own evidence
d = run(clean(ccj_assessable=False), PackState(missing_documents=["credit_report"]))
check("request more info with missing doc -> high", (d.outcome, d.confidence), ("Request more info", "high"))
check("...unassessed rules are still listed", any("County court judgments: Not assessed" in x for x in d.not_assessed), True)
d = run(clean(ccj_assessable=False), PackState(missing_documents=["credit_report"], scan_documents=["bank_statements"]))
check("request more info, scan in pack -> medium", d.confidence, "medium")
fd = clean(turnover_current=fv(100000.0), turnover_prior=fv(100000.0), monthly_inflows=inflows(100000), sector=SectorFact())
d = run(fd)
check("decline with another rule unknown -> still high", (d.outcome, d.confidence), ("Auto-decline", "high"))
check("...and the unknown rule is listed", any(x.startswith("Excluded sector: Not assessed") for x in d.not_assessed), True)
d = run(fd, PackState(scan_documents=["credit_report"]))
check("decline: scan of an unrelated document -> high", d.confidence, "high")
d = run(clean(turnover_current=fv(100000.0, pc="not_checkable_scan"), turnover_prior=fv(100000.0), monthly_inflows=inflows(100000)),
        PackState(scan_documents=["accounts"], second_read={"min_annual_revenue": "agree"}))
check("decline resting on a confirmed scan -> medium", (d.outcome, d.confidence), ("Auto-decline", "medium"))
d = run(clean(turnover_current=fv(140000.0), turnover_prior=fv(140000.0), monthly_inflows=inflows(140000)))
check("decline near its threshold (revenue 140,000) -> medium", (d.outcome, d.confidence), ("Auto-decline", "medium"))
d = run(clean(turnover_current=fv(100000.0), turnover_prior=fv(100000.0), monthly_inflows=inflows(100000), amount_requested=fv(100000.0)))
check("decline: unrelated near-threshold amount ignored -> high", d.confidence, "high")
d = run(clean(sector=SectorFact()))
check("refer outcomes keep the literal rule (unknown hard rule -> low)", (d.outcome, d.confidence), ("Refer: standard review", "low"))

print(f"routing and confidence tests: {passed} passed, {failed} failed (offline, not run on the API)")
sys.exit(1 if failed else 0)