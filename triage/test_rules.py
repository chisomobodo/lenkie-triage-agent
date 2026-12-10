
import sys
from datetime import date
from pathlib import Path
sys.path.insert(0, str(Path(__file__).parent))
from policy import load_policy
from facts import Facts, Fv, DirectorFact, CcjFact, DirectorCheck, SectorFact
from models import Evidence
import rules

pol = load_policy()
APP = date(2026, 11, 16)
E = lambda d="ST01/x.pdf", p=1, q="q": Evidence(document=d, page=p, quote=q)
passed = failed = 0


def check(name, got, want):
    global passed, failed
    if got == want:
        passed += 1
    else:
        failed += 1
        print(f"FAIL: {name}: got {got!r}, wanted {want!r}")


def fv(v): return Fv(value=v, ev=E())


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


def status(rule, f): return rule(f, pol).status


# --- the clean pack passes every hard rule and raises no soft flag or contradiction
ev = rules.evaluate(clean(), pol)
check("clean hard", [r.status for r in ev["hard"]], ["pass"] * 8)
check("clean soft", [r.status for r in ev["soft"]], ["pass"] * 5)
check("clean contradictions", [r.status for r in ev["contradictions"]], ["pass"] * 2)

# --- hard rule 3: revenue (exactly £150,000 passes)
for v, want in [(149999, "fail"), (150000, "pass"), (150001, "pass")]:
    f = clean(turnover_current=fv(float(v)), turnover_prior=fv(float(v)), monthly_inflows={f"2026-{m:02d}-28": v / 12 for m in range(5, 11)})
    check(f"revenue {v}", status(rules.min_annual_revenue, f), want)
f = clean(turnover_current=fv(140000.0))        # bank inflows 564,000 conflict with accounts 140,000 -> refer, not decline
check("revenue below + bank conflict", status(rules.min_annual_revenue, f), "unknown")
check("revenue below + bank conflict is a contradiction", status(rules.accounts_bank_mismatch, f), "fail")
f = clean(period_start=fv(date(2026, 1, 1)), period_end=fv(date(2026, 6, 30)), turnover_current=fv(100000.0), monthly_inflows={})
check("short accounts period below threshold", status(rules.min_annual_revenue, f), "unknown")
check("revenue missing", status(rules.min_annual_revenue, clean(turnover_current=Fv())), "unknown")

# --- hard rule 2: trading 12 months from incorporation (exactly 12 passes)
for d, want in [(date(2025, 11, 16), "pass"), (date(2025, 11, 17), "fail"), (date(2026, 3, 16), "fail")]:
    check(f"incorporated {d}", status(rules.min_trading_months, clean(incorporation_date=fv(d))), want)
check("months_between", [rules.months_between(date(2025, 11, 16), date(2026, 11, 16)), rules.months_between(date(2025, 11, 17), date(2026, 11, 16))], [12, 11])

# --- hard rule 1: UK limited company
check("UK ok", status(rules.uk_company, clean()), "pass")
check("England and Wales ok", status(rules.uk_company, clean(registered_in=fv("England and Wales"))), "pass")
check("Ireland fails", status(rules.uk_company, clean(registered_in=fv("Ireland"), legal_form=fv("Private company limited by shares (Ireland)"))), "fail")
check("unrecognised value is unknown", status(rules.uk_company, clean(registered_in=fv("Great Britain"))), "unknown")
check("LLP in UK is unknown", status(rules.uk_company, clean(legal_form=fv("Limited liability partnership"))), "unknown")

# --- hard rule 4: CCJs
def ccjs(*items): return clean(ccjs=[CcjFact(debtor=d, is_company=c, amount=float(a), status=s, judgment_date=j, ev=E()) for d, c, a, s, j in items])
J = date(2026, 6, 16)
CO = "Harbour Lane Kitchens Ltd"
check("single 5,000 passes", status(rules.ccj, ccjs((CO, True, 5000, "unsatisfied", J))), "pass")
check("single 5,001 fails", status(rules.ccj, ccjs((CO, True, 5001, "unsatisfied", J))), "fail")
check("two of 2,500 pass (5,000 combined)", status(rules.ccj, ccjs((CO, True, 2500, "unsatisfied", J), (CO, True, 2500, "unsatisfied", J))), "pass")
check("two of 3,000 fail (combined)", status(rules.ccj, ccjs((CO, True, 3000, "unsatisfied", J), (CO, True, 3000, "unsatisfied", J))), "fail")
check("satisfied 8,000 passes", status(rules.ccj, ccjs((CO, True, 8000, "satisfied", J))), "pass")
check("director 5,500 fails", status(rules.ccj, ccjs(("Ann Lee", False, 5500, "unsatisfied", J))), "fail")
check("company 3,000 + director 3,000 pass (per debtor)", status(rules.ccj, ccjs((CO, True, 3000, "unsatisfied", J), ("Ann Lee", False, 3000, "unsatisfied", J))), "pass")
check("judgment exactly 12 months ago not counted", status(rules.ccj, ccjs((CO, True, 6000, "unsatisfied", date(2025, 11, 16)))), "pass")
check("judgment 12 months less a day counted", status(rules.ccj, ccjs((CO, True, 6000, "unsatisfied", date(2025, 11, 17)))), "fail")
check("unreadable status is unknown", status(rules.ccj, ccjs((CO, True, 6000, "unreadable", J))), "unknown")
check("CCJ section not usable", status(rules.ccj, clean(ccj_assessable=False)), "unknown")

# --- hard rule 5: directors (all current directors; last 6 years)
def chk(text, name="Bo Ray"):
    base = [DirectorCheck(director="Ann Lee", result_text="None recorded", ev=E()), DirectorCheck(director=name, result_text=text, ev=E())]
    return clean(director_checks=base)
check("bankruptcy 16 Nov 2023 fails", status(rules.director_history, chk("Bankruptcy - 16 Nov 2023")), "fail")
check("bankruptcy exactly 6 years ago not counted", status(rules.director_history, chk("Bankruptcy - 16 Nov 2020")), "pass")
check("bankruptcy 6 years less a day counted", status(rules.director_history, chk("Bankruptcy - 17 Nov 2020")), "fail")
check("disqualification recent fails", status(rules.director_history, chk("Disqualification - 01 Mar 2025")), "fail")
check("bankruptcy without a date is unknown", status(rules.director_history, chk("Bankruptcy")), "unknown")
check("one bad director among several", status(rules.director_history, chk("Bankruptcy - 16 Nov 2023", name="Bo Ray")), "fail")
f = clean(directors=[DirectorFact(name="Ann Lee", status="Current"), DirectorFact(name="Cy New", status="Current")])
check("director missing from the report is unknown", status(rules.director_history, f), "unknown")
f = clean(directors=[DirectorFact(name="Ann Lee", status="Current"), DirectorFact(name="Old Man", status="Resigned")])
check("resigned director ignored", status(rules.director_history, f), "pass")

# --- hard rule 6: status keywords searched in the text AND the quote
for t, q, want in [("Active", "Company status: Active", "pass"), ("In liquidation", "q", "fail"), ("Active", "Active - winding-up petition filed", "fail"),
                   ("Active - proposal to strike off", "q", "pass"), ("In administration", "q", "fail")]:
    check(f"status {t}/{q}", status(rules.company_status, clean(company_status=Fv(value=t, ev=E(q=q)))), want)

# --- hard rule 7 sector, rule 8 average balance (exactly zero fails)
check("sector yes fails", status(rules.excluded_sector, clean(sector=SectorFact(status="yes", sector="gambling", ev=E()))), "fail")
check("sector unclear is unknown", status(rules.excluded_sector, clean(sector=SectorFact(status="unclear"))), "unknown")
check("sector not yet checked is unknown", status(rules.excluded_sector, clean(sector=SectorFact())), "unknown")
def bal(a, b, c):
    ks = ["2026-08-31", "2026-09-30", "2026-10-31"]
    return clean(month_end_balances=dict(zip(ks, [a, b, c])))
check("average 1 passes", status(rules.average_balance, bal(1, 1, 1)), "pass")
check("average exactly 0 fails", status(rules.average_balance, bal(3, 0, -3)), "fail")
check("average negative fails", status(rules.average_balance, bal(-2000, -5000, 1000)), "fail")
check("one negative month but positive average passes", status(rules.average_balance, bal(5000, -1000, 2000)), "pass")
check("two months only is unknown", status(rules.average_balance, clean(month_end_balances={"2026-09-30": 1.0, "2026-10-31": 1.0})), "unknown")
f = clean(month_end_balances={"2026-07-31": -9e9, "2026-08-31": 3.0, "2026-09-30": 3.0, "2026-10-31": 3.0})
check("only the last 3 months count", status(rules.average_balance, f), "pass")

# --- soft rules (fail = flag raised)
for pri, cur, want in [(100000, 80000, "pass"), (100000, 79900, "fail"), (100000, 100000, "pass")]:
    check(f"revenue fall {pri}->{cur}", status(rules.revenue_fall, clean(turnover_prior=fv(float(pri)), turnover_current=fv(float(cur)))), want)
check("one year of accounts is unknown", status(rules.revenue_fall, clean(turnover_prior=Fv())), "unknown")
for n, want in [(3, "pass"), (4, "fail")]:
    check(f"{n} returned payments", status(rules.returned_payments, clean(returned_payments=[E()] * n)), want)
for n, want in [(2, "pass"), (3, "fail")]:
    check(f"{n} lenders", status(rules.other_lenders, clean(lender_evidence={f"L{i}": [E()] for i in range(n)})), want)
check("hmrc evidence flags", status(rules.hmrc_overdue, clean(hmrc_evidence=[E()])), "fail")
check("no hmrc evidence passes", status(rules.hmrc_overdue, clean()), "pass")
check("accounts exactly 12 months old not flagged", status(rules.accounts_age, clean(period_end=fv(date(2025, 11, 16)))), "pass")
check("accounts 12 months and 1 day old flagged", status(rules.accounts_age, clean(period_end=fv(date(2025, 11, 15)))), "fail")

# --- contradictions
def bank(annual): return clean(monthly_inflows={f"2026-{m:02d}-28": annual / 12 for m in range(5, 11)}, turnover_current=fv(400000.0))
check("mismatch exactly 25% not flagged", status(rules.accounts_bank_mismatch, bank(300000)), "pass")
check("mismatch just over 25% flagged", status(rules.accounts_bank_mismatch, bank(299000)), "fail")
check("mismatch skipped for old accounts", status(rules.accounts_bank_mismatch, clean(period_end=fv(date(2025, 3, 31)), turnover_current=fv(1e6))), "unknown")
check("mismatch skipped for short period", status(rules.accounts_bank_mismatch, clean(period_start=fv(date(2026, 1, 1)), period_end=fv(date(2026, 6, 30)))), "unknown")
check("Ltd vs Limited and punctuation ignored", status(rules.company_details, clean(names={"application": fv("Harbour Lane Kitchens Ltd"), "companies_house": fv("HARBOUR LANE KITCHENS LIMITED."), "credit_report": fv("Harbour Lane Kitchens Ltd")})), "pass")
check("different name flagged", status(rules.company_details, clean(names={"application": fv("Harbour Lane Kitchens Ltd"), "companies_house": fv("Harbour Lane Catering Ltd")})), "fail")
check("different number flagged", status(rules.company_details, clean(numbers={"application": fv("SY100001"), "companies_house": fv("SY100002")})), "fail")

print(f"\nrule-engine boundary tests: {passed} passed, {failed} failed (offline, not run on the API)")
sys.exit(1 if failed else 0)