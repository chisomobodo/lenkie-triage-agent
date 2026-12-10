
import json, sys, tempfile
from datetime import date
from pathlib import Path
sys.path.insert(0, str(Path(__file__).parent))
sys.path.insert(0, str(Path(__file__).parent.parent / "extraction"))
from policy import load_policy
from facts import Facts, Fv, DirectorFact, CcjFact, DirectorCheck, SectorFact
from models import Evidence, Summary
import rules
from routing import PackState, route
import second_read as sr
from model_steps import Steps, NeedsLive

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




DATA = Path("data")
SC = "not_checkable_scan"
def inflows(annual): return {f"2026-{m:02d}-28": annual / 12 for m in range(5, 11)}
def saved(tmp, answers):
    for n, raw in answers.items():
        json.dump({"raw": raw, "usage": {}}, open(Path(tmp) / f"{n}.json", "w"))
    return Steps(tmp, live=False)
def hard_of(f): return rules.evaluate(f, pol)["hard"]
def outcome(f, verdicts):
    return route(f, rules.evaluate(f, pol), PackState(second_read=verdicts), pol).outcome

# ------------------------------------------------ revenue
rev = lambda **kw: clean(turnover_current=fv(100000.0, d="T/accounts.pdf", p=3, pc=SC), turnover_prior=fv(100000.0), monthly_inflows=inflows(100000), **kw)
f = rev()
check("revenue rule fails on this fixture", [r.status for r in hard_of(f) if r.rule_id == "min_annual_revenue"], ["fail"])
A = lambda v, found=True: {"found": found, "value": v, "quote": "Turnover"}
with tempfile.TemporaryDirectory() as t:
    v, au = sr.run_second_reads("T", f, pol, hard_of(f), DATA, saved(t, {"T_second_min_annual_revenue_p3": A(100000)}))
    check("revenue identical -> agree", v, {"min_annual_revenue": "agree"})
    check("agree -> the decline stands", outcome(f, v), "Auto-decline")
for name, ans in [("one digit different", A(100200)), ("much higher", A(160000)), ("not found", A(None, False)), ("no tool call", {"_no_tool_call": True}),
                  ("found but null", A(None))]:
    with tempfile.TemporaryDirectory() as t:
        v, _ = sr.run_second_reads("T", f, pol, hard_of(f), DATA, saved(t, {"T_second_min_annual_revenue_p3": ans}))
        check(f"revenue {name} -> disagree", v, {"min_annual_revenue": "disagree"})
        check(f"revenue {name} -> never a decline (negative control)", outcome(f, v) != "Auto-decline", True)
check("no second read at all -> not a decline", outcome(f, {}), "Refer: standard review")

# ------------------------------------------------ runs only when it should
fd = clean(turnover_current=fv(100000.0, d="T/accounts.pdf", p=3, pc="confirmed"), turnover_prior=fv(100000.0), monthly_inflows=inflows(100000))
check("digital evidence -> no second read", sr.plan("T", fd, pol, hard_of(fd), DATA), {})
fp = clean(turnover_current=fv(400000.0, pc=SC), turnover_prior=fv(400000.0), monthly_inflows=inflows(400000))
check("passing rule -> no second read", sr.plan("T", fp, pol, hard_of(fp), DATA), {})
fn = rev().model_copy(update={"turnover_current": fv(100000.0, d="T/accounts.pdf", p=None, pc=SC)})
v, au = sr.run_second_reads("T", fn, pol, hard_of(fn), DATA, Steps(tempfile.mkdtemp(), live=False))
check("no cited page -> not_run", v, {"min_annual_revenue": "not_run"})
fs = clean(company_status=Fv(value="Active - in liquidation", ev=E(pc=SC, q="Company status: Active - in liquidation")))
v, au = sr.run_second_reads("T", fs, pol, hard_of(fs), DATA, Steps(tempfile.mkdtemp(), live=False))
check("rule with no spec -> not_run", (v, au["company_status"]["why"]), ({"company_status": "not_run"}, "no re-read specification for this rule"))
check("not_run -> referral not decline", outcome(fs, v), "Refer: standard review")

# ------------------------------------------------ the first-read figure never reaches a prompt
calls, _ = sr.plan("T", f, pol, hard_of(f), DATA)["min_annual_revenue"]
check("prompt has no first-read figure", any(x in calls[0]["prompt"] for x in ("100000", "100,000")), False)

# ------------------------------------------------ missing saved answer and API errors
try:
    sr.run_second_reads("T", f, pol, hard_of(f), DATA, Steps(tempfile.mkdtemp(), live=False)); check("missing answer raises", "no error", "NeedsLive")
except NeedsLive:
    check("missing answer raises", True, True)
orig = sr._call_page
sr._call_page = lambda c: (_ for _ in ()).throw(RuntimeError("API down"))
with tempfile.TemporaryDirectory() as t:
    stl = Steps(t, live=True)
    v, au = sr.run_second_reads("T", f, pol, hard_of(f), DATA, stl)
    check("API error -> not_run", v, {"min_annual_revenue": "not_run"})
    check("API error saves nothing", list(Path(t).iterdir()), [])
sr._call_page = orig

# ------------------------------------------------ CCJs
def ccj_facts(amount=6000.0, status="Unsatisfied", jd=date(2026, 5, 1)):
    return clean(ccjs=[CcjFact(debtor="Zed Co Ltd", is_company=True, amount=amount, status=status, judgment_date=jd, ev=E(d="T/credit_report.pdf", p=2, pc=SC))])
fc = ccj_facts()
check("ccj rule fails on this fixture", [r.status for r in hard_of(fc) if r.rule_id == "ccj"], ["fail"])
ROW = {"amount": 6000, "status": "Unsatisfied", "judgment_date": "2026-05-01", "against": "ZED CO LTD"}
cases = [("identical", [ROW], "agree"), ("amount 6,200", [dict(ROW, amount=6200)], "disagree"), ("status Satisfied", [dict(ROW, status="Satisfied")], "disagree"),
         ("date differs", [dict(ROW, judgment_date="2026-05-02")], "disagree"), ("bad date", [dict(ROW, judgment_date="May 2026")], "disagree"),
         ("different debtor", [dict(ROW, against="Other Ltd")], "disagree"), ("extra row", [ROW, dict(ROW, amount=100)], "disagree"), ("no rows", [], "disagree")]
for name, rows, want in cases:
    with tempfile.TemporaryDirectory() as t:
        v, _ = sr.run_second_reads("T", fc, pol, hard_of(fc), DATA, saved(t, {"T_second_ccj_p2": {"rows": rows}}))
        check(f"ccj {name} -> {want}", v, {"ccj": want})
        if want == "disagree": check(f"ccj {name} -> never a decline", outcome(fc, v) != "Auto-decline", True)
with tempfile.TemporaryDirectory() as t:
    v, _ = sr.run_second_reads("T", fc, pol, hard_of(fc), DATA, saved(t, {"T_second_ccj_p2": {"rows": [ROW]}}))
    check("ccj agree -> decline stands", outcome(fc, v), "Auto-decline")
with tempfile.TemporaryDirectory() as t:
    v, _ = sr.run_second_reads("T", fc, pol, hard_of(fc), DATA, saved(t, {"T_second_ccj_p2": {"_no_tool_call": True}}))
    check("ccj no tool call -> disagree", v, {"ccj": "disagree"})
calls, _ = sr.plan("T", fc, pol, hard_of(fc), DATA)["ccj"]
check("ccj prompt has no first-read figure", any(x in calls[0]["prompt"] for x in ("6000", "6,000", "Zed")), False)

# ------------------------------------------------ month-end balances (negative figures)
def bal_facts(vals=(-4000.0, -3000.0, -2000.0)):
    ks = ["2026-08-31", "2026-09-30", "2026-10-31"]
    return clean(month_end_balances=dict(zip(ks, vals)), month_end_evidence={k: E(d="T/bank_statements.pdf", p=i + 1, pc=SC) for i, k in enumerate(ks)})
fb = bal_facts()
check("balance rule fails on this fixture", [r.status for r in hard_of(fb) if r.rule_id == "average_balance"], ["fail"])
good = {"T_second_average_balance_2026-08_p1": {"found": True, "last_transaction_date": "2026-08-29", "balance": -4000},
        "T_second_average_balance_2026-09_p2": {"found": True, "last_transaction_date": "2026-09-30", "balance": -3000},
        "T_second_average_balance_2026-10_p3": {"found": True, "last_transaction_date": "2026-10-30", "balance": -2000}}
with tempfile.TemporaryDirectory() as t:
    v, _ = sr.run_second_reads("T", fb, pol, hard_of(fb), DATA, saved(t, good))
    check("balances identical -> agree", v, {"average_balance": "agree"})
    check("balances agree -> decline stands", outcome(fb, v), "Auto-decline")
def tweak(k, **kw):
    d = json.loads(json.dumps(good)); d[k].update(kw); return d
for name, ans in [("sign flipped", tweak("T_second_average_balance_2026-09_p2", balance=3000)), ("one balance different", tweak("T_second_average_balance_2026-08_p1", balance=-4001)),
                  ("transaction in wrong month", tweak("T_second_average_balance_2026-10_p3", last_transaction_date="2026-11-02")),
                  ("not found", tweak("T_second_average_balance_2026-10_p3", found=False)), ("null balance", tweak("T_second_average_balance_2026-10_p3", balance=None)),
                  ("bad date", tweak("T_second_average_balance_2026-10_p3", last_transaction_date="30 Oct"))]:
    with tempfile.TemporaryDirectory() as t:
        v, _ = sr.run_second_reads("T", fb, pol, hard_of(fb), DATA, saved(t, ans))
        check(f"balances {name} -> disagree", v, {"average_balance": "disagree"})
        check(f"balances {name} -> never a decline", outcome(fb, v) != "Auto-decline", True)
calls, _ = sr.plan("T", fb, pol, hard_of(fb), DATA)["average_balance"]
check("balance: one call per month-end", len(calls), 3)
check("balance prompt has no first-read figure", any(x in c["prompt"] for c in calls for x in ("4000", "4,000", "3000", "3,000", "2000", "2,000")), False)
check("balance prompt names the month only", "August 2026" in calls[0]["prompt"], True)

# ------------------------------------------------ agreement check mode (rule PASSES; used by check_second_read.py)
fpass = clean(turnover_current=fv(400000.0, d="T/accounts.pdf", p=3, pc=SC), turnover_prior=fv(400000.0), monthly_inflows=inflows(400000))
with tempfile.TemporaryDirectory() as t:
    v, au = sr.run_second_reads("T", fpass, pol, hard_of(fpass), DATA, saved(t, {"T_second_min_annual_revenue_p3": A(400000)}), require_fail=False, rule_status=("pass",))
    check("agreement mode: passing scan figure re-read identical -> agree", v, {"min_annual_revenue": "agree"})
with tempfile.TemporaryDirectory() as t:
    v, au = sr.run_second_reads("T", fpass, pol, hard_of(fpass), DATA, saved(t, {"T_second_min_annual_revenue_p3": A(40000)}), require_fail=False, rule_status=("pass",))
    check("agreement mode: misread passing figure -> disagree (a finding to report)", v, {"min_annual_revenue": "disagree"})

print(f"\nsecond-read tests: {passed} passed, {failed} failed (offline, fake model answers)")
sys.exit(1 if failed else 0)