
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
import figures
from figures import company_identity, requested_amount, unbracket, scrub_roles, key_figures, names_in, scrub, numbers_in, numbers_ok, words_ok, review_input, template_summary
import model_steps as ms
from model_steps import Steps, NeedsLive, interpret_sector, combine_sector, run_sector, run_review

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




DESC = "We run a busy neighbourhood cafe and bakery selling coffee and cakes to local office workers."
BET = "We operate an online sportsbook and casino website taking bets from customers."


def base(**over):
    return clean(business_description=fv(DESC), company_credit_score=fv(720.0), director_credit_scores=[fv(680.0), fv(705.0)], **over)


def steps_with(tmp, answers, live=False):
    """Pre-saved fake model answers in a temp folder, like saved real ones."""
    for name, raw in answers.items():
        json.dump({"raw": raw, "usage": {"input_tokens": 10, "output_tokens": 5}}, open(Path(tmp) / f"{name}.json", "w"))
    return Steps(tmp, live=live)


# --- 1. sector verdict for one answer
S = pol.hard_rules.excluded_sectors
sec = S[0]
check("sector sectors exist", len(S) > 0, True)
check("yes grounded", interpret_sector({"status": "yes", "sector": sec, "quote": "online sportsbook and casino"}, BET, pol)[0], "yes")
check("yes quote not in text -> unclear", interpret_sector({"status": "yes", "sector": sec, "quote": "illegal casino operator"}, BET, pol)[0], "unclear")
check("yes sector not in config -> unclear", interpret_sector({"status": "yes", "sector": "cafes", "quote": "online sportsbook"}, BET, pol)[0], "unclear")
check("yes no quote -> unclear", interpret_sector({"status": "yes", "sector": sec}, BET, pol)[0], "unclear")
check("no", interpret_sector({"status": "no"}, DESC, pol)[0], "no")
check("no tool call", interpret_sector({"_no_tool_call": True}, DESC, pol)[0], "unclear")
check("bad status", interpret_sector({"status": "maybe"}, DESC, pol)[0], "unclear")

# --- 2. two-read combination: a yes needs both; any doubt refers
Y = ("yes", sec, ""); Y2 = ("yes", S[-1], ""); N = ("no", None, ""); U = ("unclear", None, "")
check("yes+yes same", combine_sector(Y, Y), ("yes", sec))
check("yes+yes different sector", combine_sector(Y, Y2)[0] if len(S) > 1 else "unclear", "unclear")
check("yes+no", combine_sector(Y, N), ("unclear", None))
check("yes+unclear", combine_sector(Y, U), ("unclear", None))
check("no+no", combine_sector(N, N), ("no", None))
check("no+unclear", combine_sector(N, U), ("unclear", None))

# --- 3. run_sector with saved fake answers; names removed before sending; no description -> unclear
import tempfile
with tempfile.TemporaryDirectory() as tmp:
    f = base()
    st = steps_with(tmp, {"T_sector_1": {"status": "no"}, "T_sector_2": {"status": "no"}})
    sf, au = run_sector("T", f, pol, st)
    check("run_sector no", sf.status, "no")
    check("run_sector evidence from description", sf.ev, f.business_description.ev)
    check("run_sector saved", au["source"], ["saved", "saved"])
    try:
        run_sector("T2", f, pol, st); check("missing saved answer raises", "no error", "NeedsLive")
    except NeedsLive:
        check("missing saved answer raises", True, True)
    check("no description", run_sector("T3", clean(), pol, st)[0].status, "unclear")
    check("replay never counts live calls", st.calls, 0)

# --- 4. names are scrubbed
f = base()
check("names found", {"Harbour Lane Kitchens Ltd", "Ann Lee", "Bo Ray"} <= set(names_in(f)), True)
check("scrub", scrub("Ann Lee of Harbour Lane Kitchens Ltd owes", names_in(f)), "[name removed] of [name removed] owes")
check("scrub case-insensitive", "ann lee" in scrub("ANN LEE and ann lee", names_in(f)).lower(), False)

check("roles: company", scrub_roles("Harbour Lane Kitchens Ltd owes", f), "[the company] owes")
check("roles: director", scrub_roles("judgment against Ann Lee", f), "judgment against [a director]")
g = f.model_copy(update={"ccjs": [CcjFact(debtor="Zed Stranger", is_company=False, amount=5000.0, status="Unsatisfied", judgment_date=date(2026, 5, 1), ev=E())]})
check("roles: unknown debtor", scrub_roles("against Zed Stranger", g), "against [an individual]")
tx2, _ = review_input(g, pol, route(g, rules.evaluate(g, pol), PackState(), pol), [])
check("review input has no names but has roles", ("Ann Lee" in tx2, "Harbour Lane" in tx2, "Zed Stranger" in tx2), (False, False, False))

h = f.model_copy(update={"names": {"application": fv("Harbour Lane Kitchens Ltd"), "companies_house": fv("Harbour Lane Kitchen Limited")}})
check("roles: differing company names stay distinguishable", scrub_roles("Harbour Lane Kitchens Ltd / Harbour Lane Kitchen Limited", h),
      "[the company as named on the application form] / [the company as named on the Companies House record]")

# --- 5. number and word checks
allowed = numbers_in("[F1] revenue £558,000; age 59 months; score 720")
check("numbers_in", allowed, {558000.0, 59.0, 720.0})
check("number ok", numbers_ok("Revenue was £558,000 and score 720.", allowed), [])
check("number invented", numbers_ok("Revenue was £560,000.", allowed), ["560000.0"])
check("number abbreviated caught", numbers_ok("Revenue about £558k", allowed), ["558.0"])
check("fact refs ignored", numbers_in("[F12] hello"), set())
check("words ok", words_ok("short text", 10), [])
check("words too long", words_ok("a " * 12, 10), ["longer than 10 words"])
check("approve wording", words_ok("We recommend this", 10), ["contains approval or recommendation wording"])
check("approved wording", words_ok("This is approved", 10)[0], "contains approval or recommendation wording")

# --- 6. key figures
f = base()
kf = {k.name: k for k in key_figures(f, pol)}
check("kf revenue", kf["revenue"].value, "£558,000")
check("kf average balance", kf["average_bank_balance"].value, "£16,867")
check("kf age", kf["company_age"].value, "5 years 0 months (60 months)")
check("kf company score", kf["company_credit_score"].value, "720")
check("kf director scores", kf["director_credit_scores"].value, "680, 705")
check("kf missing profit stays missing", kf["profit_before_tax"].value, None)
check("kf evidence on revenue", len(kf["revenue"].evidence), 1)
check("kf missing has no evidence", kf["profit_before_tax"].evidence, [])
check("kf seven figures", len(kf), 7)
f2 = base(month_end_balances={"2026-10-31": 5000.0})
check("kf balance with too few months", {k.name: k for k in key_figures(f2, pol)}["average_bank_balance"].value, None)

# --- 7. review input and template
d = route(f, rules.evaluate(f, pol), PackState(), pol)
kfs = key_figures(f, pol)
text, evm = review_input(f, pol, d, kfs)
check("input has outcome", "OUTCOME (decided by the rules" in text and d.outcome in text, True)
check("input has no names", any(n in text for n in names_in(f)), False)
check("input numbered from F1", "[F1] Business description" in text, True)
check("evidence map covers every fact", set(evm) == set(range(1, len(evm) + 1)) and len(evm) > 5, True)
tpl = template_summary(d, kfs, pol)
check("template has outcome", d.outcome in tpl, True)
check("template numbers all from input", numbers_ok(tpl, numbers_in(text)), [])
check("template missing figure", "profit before tax not available" in tpl, True)

# --- 7b. fixes found in the first live run
from rules import money, revenue_fall
check("money negative", money(-3000), "-£3,000")
check("money positive", money(1234.4), "£1,234")
r = revenue_fall(base(), pol)        # prior 535,000 -> current 558,000: revenue ROSE
check("revenue rise is not called a fall", r.value, "no fall: revenue rose 4.3% (£535,000 to £558,000)")
check("revenue rise passes", r.status, "pass")
r = revenue_fall(base(turnover_current=fv(400000.0)), pol)
check("real fall wording", r.value, "25.2% fall (£535,000 to £400,000)")
check("real fall fails", r.status, "fail")
dd = route(clean(amount_requested=fv(150000.0)), rules.evaluate(clean(amount_requested=fv(150000.0)), pol), PackState(), pol)
tx, _ = review_input(clean(amount_requested=fv(150000.0)), pol, dd, [])
check("routing reason shown to the reviewer", "Why the rules chose this outcome: amount £150,000 is over £100,000" in tx, True)

# --- 8. review step with fake answers
GOOD = {"summary": "A cafe with revenue £558,000 and company score 720. The rules routed it to review.",
        "red_flags": [{"text": "Profit before tax is not available.", "facts": [3]}]}
with tempfile.TemporaryDirectory() as tmp:
    st = steps_with(tmp, {"T_review_1": GOOD})
    s, fl, au = run_review("T", f, pol, d, kfs, st)
    check("good summary kept", (s.source, s.figure_check), ("model", "passed"))
    check("good flag kept", [(x.source, x.text) for x in fl], [("model", "Profit before tax is not available.")])
    check("flag evidence linked", fl[0].evidence, evm[3])
# role labels the model copied with their brackets are shown as plain words (seen on FP02 and FP03); fact references stay
check("unbracket: labels", unbracket("[The company] and [a director] and [the company as named on the credit report] and [An individual]'s"),
      "The company and a director and the company as named on the credit report and An individual's")
# company name for the page: from the documents, by Python; never a director's name; mismatches are noted, not hidden
_n = lambda s, d: Fv(value=s, ev=Evidence(document=d, page=1, quote="Company name " + s, page_check="confirmed"))
_f = Facts(names={"companies_house": _n("Harbour Lane Kitchens Ltd", "ST01/companies_house_record.pdf"), "application": _n("Harbour Lane Kitchens Limited", "ST01/application_form.json")},
           numbers={"companies_house": Fv(value="SY100001")})
_id = company_identity(_f)
check("identity: Companies House name first", _id["company_name"], "Harbour Lane Kitchens Ltd")
check("identity: number", _id["company_number"], "SY100001")
check("identity: Ltd vs Limited is not a mismatch", _id["company_name_note"], None)
check("identity: evidence is the Companies House line", _id["company_name_evidence"][0].document, "ST01/companies_house_record.pdf")
_f2 = Facts(names={"companies_house": _n("Harbour Lane Kitchens Ltd", "a.pdf"), "application": _n("Harbour Lane Foods Ltd", "b.json")})
check("identity: different names are noted", "Harbour Lane Foods Ltd" in (company_identity(_f2)["company_name_note"] or ""), True)
_f3 = Facts(names={"application": _n("Only Application Ltd", "b.json")})
check("identity: falls back to the application form", company_identity(_f3)["company_name"], "Only Application Ltd")
_ra = requested_amount(Facts(amount_requested=Fv(value=40000.0, ev=Evidence(document="ST01/application_form.json", page=1, quote="Amount requested 40000", page_check="confirmed"))))
check("requested amount: formatted with evidence", (_ra["amount_requested"], _ra["amount_requested_evidence"][0].document), ("£40,000", "ST01/application_form.json"))
check("requested amount: missing stays None", requested_amount(Facts())["amount_requested"], None)
check("identity: nothing found stays empty", company_identity(Facts()), {"company_name": None, "company_number": None, "company_name_note": None, "company_name_evidence": []})
check("identity: no director names", "Okafor" in str(company_identity(Facts(directors=[DirectorFact(name="Imran Okafor-Bell", status="x")]))), False)
check("unbracket: bare labels", unbracket("The [company] provides services. A [director] and an [individual], also [the director]."),
      "The company provides services. A director and an individual, also the director.")
check("unbracket: fact references and other brackets kept", unbracket("see [F3] and [other] text"), "see [F3] and [other] text")
with tempfile.TemporaryDirectory() as tmp:
    br = dict(GOOD, summary="[The company] has revenue £558,000.", red_flags=[{"text": "[A director] has a low score.", "facts": [3]}])
    s, fl, au = run_review("T", f, pol, d, kfs, steps_with(tmp, {"T_review_1": br}))
    check("run_review shows plain words, no label brackets", (s.text, [x.text for x in fl]), ("The company has revenue £558,000.", ["A director has a low score."]))
with tempfile.TemporaryDirectory() as tmp:
    bad = dict(GOOD, summary="Revenue is £560,000 for this cafe.")
    s, fl, au = run_review("T", f, pol, d, kfs, steps_with(tmp, {"T_review_1": bad}))
    check("invented figure -> template", (s.source, s.figure_check), ("template", "failed_replaced_by_template"))
    check("template text used", s.text, tpl)
    check("problem recorded", "summary_problems" in au, True)
with tempfile.TemporaryDirectory() as tmp:
    bad = dict(GOOD, summary="We recommend this application. " + "word " * 5)
    s, *_ = run_review("T", f, pol, d, kfs, steps_with(tmp, {"T_review_1": bad}))
    check("recommend wording -> template", s.source, "template")
with tempfile.TemporaryDirectory() as tmp:
    bad = dict(GOOD, summary="word " * 120)
    s, *_ = run_review("T", f, pol, d, kfs, steps_with(tmp, {"T_review_1": bad}))
    check("too long -> template", s.source, "template")
with tempfile.TemporaryDirectory() as tmp:
    s, fl, au = run_review("T", f, pol, d, kfs, steps_with(tmp, {"T_review_1": {"_no_tool_call": True}}))
    check("no tool call -> template, no flags", (s.source, fl), ("template", []))
with tempfile.TemporaryDirectory() as tmp:
    flags = [{"text": "Valid.", "facts": [2]}, {"text": "No fact cited.", "facts": []}, {"text": "Bad fact id.", "facts": [999]},
             {"text": "Invented £9,999 figure.", "facts": [2]}] + [{"text": f"Extra {i}.", "facts": [2]} for i in range(5)]
    s, fl, au = run_review("T", f, pol, d, kfs, steps_with(tmp, {"T_review_1": dict(GOOD, red_flags=flags)}))
    check("only first five flags considered", len(fl) + len(au["red_flags_dropped"]), 5)
    check("dropped flags recorded", [x["text"] for x in au["red_flags_dropped"]], ["No fact cited.", "Bad fact id.", "Invented £9,999 figure."])
    check("valid flags kept", [x.text for x in fl], ["Valid.", "Extra 0."])
with tempfile.TemporaryDirectory() as tmp:       # PACK-05 on the API: a bare string in red_flags crashed the run; it must be dropped like any bad flag
    odd = [{"text": "Valid.", "facts": [2]}, "A bare string flag.", None, {"text": 5, "facts": "x"}, {"text": "Facts not a list.", "facts": 2}]
    s, fl, au = run_review("T", f, pol, d, kfs, steps_with(tmp, {"T_review_1": dict(GOOD, red_flags=odd)}))
    check("malformed flags: no crash, valid one kept", [x.text for x in fl], ["Valid."])
    check("malformed flags: recorded as dropped", len(au["red_flags_dropped"]), 4)
with tempfile.TemporaryDirectory() as tmp:
    s, fl, au = run_review("T", f, pol, d, kfs, steps_with(tmp, {"T_review_1": dict(GOOD, red_flags="not a list")}))
    check("red_flags not a list: no crash, no flags", fl, [])
with tempfile.TemporaryDirectory() as tmp:
    try:
        run_review("T", f, pol, d, kfs, Steps(tmp, live=False)); check("missing review raises", "no error", "NeedsLive")
    except NeedsLive:
        check("missing review raises", True, True)

# --- 8b. stale saved answers: an answer saved for a different input must not be replayed
from model_steps import input_key
with tempfile.TemporaryDirectory() as tmp:
    st = Steps(tmp, live=True)
    st.get("X_review_1", lambda: ({"summary": "old"}, {"input_tokens": 1, "output_tokens": 1}), key=input_key("p", "input A"))
    check("live call records its input key", json.load(open(Path(tmp) / "X_review_1.json"))["key"], input_key("p", "input A"))
    rp = Steps(tmp, live=False)
    check("same input -> saved answer reused", rp.get("X_review_1", None, key=input_key("p", "input A"))[2], "saved")
    try:
        rp.get("X_review_1", None, key=input_key("p", "input B")); check("changed input is refused in replay", "no error", "NeedsLive")
    except NeedsLive as e:
        check("changed input is refused in replay", "stale" in str(e), True)
    calls = []
    st2 = Steps(tmp, live=True)
    raw, _, how = st2.get("X_review_1", lambda: (calls.append(1) or {"summary": "new"}, {}), key=input_key("p", "input B"))
    check("live mode asks the model again and overwrites", (raw, how, len(calls)), ({"summary": "new"}, "live", 1))
    check("overwritten answer now matches", Steps(tmp).get("X_review_1", None, key=input_key("p", "input B"))[0], {"summary": "new"})
with tempfile.TemporaryDirectory() as tmp:
    json.dump({"raw": {"summary": "legacy"}, "usage": {}}, open(Path(tmp) / "L_review_1.json", "w"))
    lg = Steps(tmp, live=False)
    check("legacy saved answer (no key) is reused", lg.get("L_review_1", None, key="k")[0], {"summary": "legacy"})
    check("legacy answer is listed as unverified", lg.unverified, ["L_review_1"])

# --- 9. a sector 'yes' with two agreeing reads gives a decline; one disagreeing read only refers
with tempfile.TemporaryDirectory() as tmp:
    g = base().model_copy(update={"business_description": fv(BET)})
    ans = {"sector": sec, "quote": "online sportsbook and casino", "status": "yes"}
    st = steps_with(tmp, {"T_sector_1": ans, "T_sector_2": ans, "U_sector_1": ans, "U_sector_2": {"status": "no"}})
    g.sector, _ = run_sector("T", g, pol, st)
    ps = PackState(second_read={"excluded_sector": "agree"})
    dd = route(g, rules.evaluate(g, pol), ps, pol)
    check("two yes reads -> decline", dd.outcome, "Auto-decline")
    g.sector, _ = run_sector("U", g, pol, st)
    dd = route(g, rules.evaluate(g, pol), PackState(), pol)
    check("split reads -> refer, never decline", dd.outcome != "Auto-decline", True)

print(f"\nstage 3e tests: {passed} passed, {failed} failed")
sys.exit(1 if failed else 0)