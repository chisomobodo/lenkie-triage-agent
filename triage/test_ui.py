"""Tests for the demo page pieces (no Streamlit, no model). """
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))
import ui_parts as ui
from make_mock_results import make

n = 0
def check(cond, msg):
    global n
    assert cond, msg
    n += 1

RT = {o: "x" for o in ui.OUTCOMES}
# every outcome renders and marks exactly one lane as chosen
for o in ui.OUTCOMES:
    res = make("T1", o).model_dump()
    d = ui.route_diagram(o, "T1", RT)
    check(d.count('class="lane chosen"') == 1, f"one chosen lane for {o}")
    check(f"--i:{ui.OUTCOMES.index(o)}" in d, f"dot position for {o}")
    for f in (ui.verdict(res, RT, {"calls": 3, "tokens_in": 1234, "tokens_out": 56}), ui.rules_html(res, {}), ui.figures_html(res), ui.flags_html(res), ui.draft_html(res), ui.audit_html(res)):
        check(isinstance(f, str) and len(f) > 20, f"renders for {o}")
# text from documents or the model is escaped
res = make("T1", "Refer: standard review").model_dump()
res["summary"]["text"] = '<script>alert(1)</script> & "q"'
res["red_flags"][0]["text"] = "<img src=x onerror=1>"
res["hard_rules"][0]["evidence"][0]["quote"] = "<b>bold</b>"
html_all = ui.verdict(res, RT) + ui.flags_html(res) + ui.rules_html(res, {})
check("<script>" not in html_all and "<img" not in html_all and "<b>bold</b>" not in html_all, "escaping")
check("&lt;script&gt;" in html_all, "escaped text still visible")
# missing figure is shown as missing, never as a number
fig = ui.figures_html(res)
check("Not found in the documents" in fig, "missing figure")

# key figure card: labelled columns, pound signs, every loan line, column warning, verbatim quote kept in the tooltip
from models import KeyFigure, Evidence
def kf(name, value, *quotes):
    return {"name": name, "value": value, "evidence": [Evidence(document="UP_x/accounts.pdf", page=2, quote=q, page_check="confirmed").model_dump() for q in quotes]}
c = ui.figures_html({"key_figures": [kf("profit_before_tax", "\u00a311,000", "Profit before taxation 11,000 10,853")]})
check("current year <b>\u00a311,000</b>" in c and "previous year \u00a310,853" in c and "Profit before taxation" in c, "labelled columns with pound signs")
check('title="Exact quote: Profit before taxation 11,000 10,853"' in c, "verbatim quote kept")
check("second column" not in c, "no warning when the first column is used")
w = ui.figures_html({"key_figures": [kf("revenue", "\u00a3148,000", "Turnover 150,000 148,000")]})
check("second column" in w, "warning when the card value is the second column")
d = ui.figures_html({"key_figures": [kf("existing_debt", "\u00a318,000", "Bank loans due within one year 7,200 7,920", "Bank loans due after more than one year 10,800 11,880")]})
check("Added from these lines" in d and "\u00a37,200" in d and "\u00a310,800" in d and "Bank loans due after more than one year" in d, "both loan lines shown and named")
check("second column" not in d, "no per-line warning on a summed figure")
one = ui.figures_html({"key_figures": [kf("revenue", "\u00a3150,000", "Turnover 150,000")]})
check("Turnover 150,000" in one and "current year" not in one, "single number shown as is")
neg = ui.figures_html({"key_figures": [kf("profit_before_tax", "-\u00a32,000", "Loss before taxation -2,000 -1,500")]})
check("-\u00a32,000" in neg and "-\u00a31,500" in neg, "negative numbers")
cs = ui.figures_html({"key_figures": [kf("company_age", "5 years 0 months (60 months)", "Date of incorporation 16 November 2021")]})
check("\u00a3" not in cs, "no pound sign on non-money figures")
bad = ui.figures_html({"key_figures": [kf("revenue", "\u00a31", "<script>x</script> 1 2")]})
check("<script>" not in bad, "escaping in figure lines")
# company name on the page
cn = ui.verdict(make("T1", "Refer: senior review").model_dump(), RT)
check("Harbour Lane Kitchens Ltd" in cn and "SY100001" in cn and "Check:" in cn, "company name, number and mismatch note shown")
check("Check:" not in ui.verdict(make("T1", "Refer: standard review").model_dump(), RT), "no note when names agree")
check("Harbour Lane" in ui.route_diagram("Refer: standard review", "T1", RT, "Harbour Lane Kitchens Ltd"), "name in the route box")
check("<i>" not in ui.route_diagram("Refer: standard review", "T1", RT, "<i>x</i>"), "company name escaped in the route box")
nn = make("T1", "Refer: standard review").model_dump(); nn["company_name"] = None
check('class="company"' not in ui.verdict(nn, RT), "no company line when no name")
# amount requested: shown with its source; missing is said plainly, never guessed; old saved results without the field show nothing
_v = ui.verdict(make("T1", "Refer: standard review").model_dump(), RT)
check("Asking to borrow <b>£40,000</b>" in _v and "application_form.json" in _v, "amount requested and its source shown")
_m = make("T1", "Refer: standard review").model_dump(); _m["amount_requested"] = None; _m["amount_requested_evidence"] = []
check("not found in the documents" in ui.verdict(_m, RT), "missing amount stated plainly")
_o = make("T1", "Refer: standard review").model_dump(); del _o["amount_requested"]
check("Asking to borrow" not in ui.verdict(_o, RT) and "Amount requested" not in ui.verdict(_o, RT), "no amount line for old saved results")
check("\\n" not in ui.CSS, "no literal backslash-n left in the CSS")
# average balance lists every month-end line; director scores never show the person's name
_ev = lambda q, pg=4: {"document": "UP_x/bank_statements.pdf", "page": pg, "quote": q, "page_check": "confirmed"}
_avg = ui.figures_html({"key_figures": [{"name": "average_bank_balance", "value": "\u00a319,567", "evidence": [
    _ev("2026-06-29 FASTER PAYMENT IN - A Ltd INV1 balance 21,000.00", 2), _ev("2026-07-31 BANK CHARGE balance 22,600.50", 3), _ev("2026-08-30 FASTER PAYMENT IN - Summit Office Supplies INV73 balance 15,100.00")]}]})
check("Average of these 3 month-end balances" in _avg and "End of June 2026: <b>\u00a321,000.00</b>" in _avg and "End of August 2026: <b>\u00a315,100.00</b>" in _avg, "average balance: three lines")
_sc = ui.figures_html({"key_figures": [{"name": "director_credit_scores", "value": "61, 63", "evidence": [
    {"document": "UP_x/credit_report.pdf", "page": 1, "quote": "Tomasz Wren 61", "page_check": "confirmed"}, {"document": "UP_x/credit_report.pdf", "page": 1, "quote": "Ada Byte 63", "page_check": "confirmed"}]}]})
check("Director 1: score <b>61</b>" in _sc and "Director 2: score <b>63</b>" in _sc, "director scores: one line each")
check("Tomasz" not in _sc and "Ada Byte" not in _sc, "director names never shown")
# audit trail: company, amount, decision, why, rule counts, model; nothing about people
_a = ui.audit_html(make("T1", "Refer: standard review").model_dump())
check(all(x in _a for x in ("Harbour Lane Kitchens Ltd", "£40,000", "Refer: standard review", "Why the rules chose this", "Rules checked", "Not used in the decision", "Policy version", "Input files (hash)")), "audit shows company, amount, decision, why, rules and keeps policy and hashes")
_n = make("T1", "Refer: standard review").model_dump(); _n["amount_requested"] = None; _n["company_name"] = None
check("Amount requested</dt><dd>not found in the documents" in ui.audit_html(_n), "audit says plainly when the amount is missing")
# audit-log table: newest first; a run with no decision never shows an outcome
_rows = [{"logged_at": "2026-12-09T10:00:00+00:00", "source": "upload", "pack_id": "UP_a", "status": "ok", "company_name": "A Ltd", "amount_requested": "\u00a310,000", "outcome": "Auto-decline", "confidence": "high", "model_calls": 8},
         {"logged_at": "2026-12-09T11:00:00+00:00", "source": "upload", "pack_id": "UP_b", "status": "error", "outcome": None}]
_t = ui.log_table(_rows)
check(_t.index("UP_b") < _t.index("UP_a"), "log table: newest first")
check("No decision (error)" in _t and "A Ltd" in _t and "Auto-decline" in _t, "log table: no-decision run shown as such")
check("No runs recorded yet" in ui.log_table([]), "log table: empty")
# usage numbers
check("29,327" in ui.verdict(res, RT, {"calls": 12, "tokens_in": 29327, "tokens_out": 4344}), "token format")
# plan card
p = ui.plan_card({"total": 14, "exact": True, "intake": 5, "readers": 3, "tagging": 2, "sector": 2, "review": 1, "second_reads": 1, "notes": []}, 40, "UP_x")
check("14" in p and "--w:35%" in p, "plan meter")
check("nothing new is sent" in ui.plan_card({"total": 0, "exact": True, "notes": []}, 40, "UP_x"), "zero plan wording")
_est = ui.plan_card({"total": 9, "exact": False, "notes": []}, 40, "UP_x")
_ex = ui.plan_card({"total": 9, "exact": True, "notes": []}, 40, "UP_x")
check("an estimate" in _est and "model calls needed" not in _est, "estimate wording")
check("model calls needed" in _ex and "estimate" not in _ex, "exact wording")
# pack rows
row = dict(pack_id="ST01", description="d", agent_outcome="Auto-decline", expected_outcome="Refer: standard review", confidence="high", routed_to="r", summary="s", soft_flags=[])
check("Differs from the key" in ui.pack_row(row), "mismatch shown")
row["expected_outcome"] = "Auto-decline"
check("Matches the key" in ui.pack_row(row), "match shown")
check("No saved result" in ui.pack_row(dict(pack_id="X", description="d", agent_outcome=None)), "no result")
check("prefers-reduced-motion" in ui.style_tag() and "max-width:720px" in ui.style_tag(), "responsive and reduced motion")
check(all(m["colour"] for m in ui.META.values()) and set(ui.META) == set(ui.OUTCOMES), "meta covers outcomes")
print(f"test_ui: {n} checks passed")