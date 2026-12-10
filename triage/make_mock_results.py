"""Test helper for the demo: writes MOCK results (labelled mock, not agent output) so the pages can be looked at without the API.
Usage: python triage/make_mock_results.py <out_folder>   (writes <out_folder>/results/<pack>.json for 8 packs)"""
import csv, sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))
from models import PackResult, RuleResult, Evidence, KeyFigure, Summary, RedFlag, Drafts

EXPECT = {"Standard": "Refer: standard review", "Decline": "Auto-decline", "Senior": "Refer: senior review", "Request info": "Request more info"}
ROUTE = {"Auto-decline": "None (lead closed; plain-English reason drafted)", "Request more info": "Applicant or broker (document request drafted)",
         "Refer: standard review": "Credit analyst", "Refer: senior review": "Senior analyst or credit manager"}

def make(pid, outcome):
    ev = Evidence(document=f"{pid}/accounts.pdf", page=2, quote="Turnover 558,000", page_check="confirmed")
    ev2 = Evidence(document=f"{pid}/credit_report.pdf", page=1, quote="County court judgments: none", page_check="not_checkable_scan")
    hard = [RuleResult(rule_id="min_annual_revenue", kind="hard", status="pass" if outcome != "Auto-decline" else "fail", value="£558,000", threshold="see policy", evidence=[ev]),
            RuleResult(rule_id="ccj", kind="hard", status="pass", value="None", evidence=[ev2]),
            RuleResult(rule_id="uk_company", kind="hard", status="unknown", note="Companies House record not provided")]
    soft = [RuleResult(rule_id="min_trading_months", kind="soft", status="pass", value="48 months")]
    return PackResult(pack_id=pid, policy_version="MOCK", policy_hash="mock0000", outcome=outcome, routed_to=ROUTE[outcome], confidence="medium",
        confidence_reasons=["mock data"], hard_rules=hard, soft_rules=soft, soft_flags=(["MOCK flag A","MOCK flag B"] if outcome=="Refer: senior review" else ["MOCK flag A"] if outcome.startswith("Refer") else []),
        not_assessed=["Director history: the credit report is a scan that could not be read."] if outcome == "Request more info" else [],
        company_name="Harbour Lane Kitchens Ltd", company_number="SY100001", company_name_note="the application form shows 'Harbour Lane Foods Ltd' (name above is from the Companies House record)" if outcome == "Refer: senior review" else None,
        company_name_evidence=[Evidence(document=f"{pid}/companies_house_record.pdf", page=1, quote="Company name Harbour Lane Kitchens Ltd", page_check="confirmed")],
        amount_requested="£40,000", amount_requested_evidence=[Evidence(document=f"{pid}/application_form.json", page=1, quote="Amount requested 40000", page_check="confirmed")],
        key_figures=[KeyFigure(name="revenue", value="£558,000", evidence=[ev]), KeyFigure(name="existing_debt", value=None), KeyFigure(name="company_age", value="4 years 11 months")],
        summary=Summary(text=f"MOCK summary for {pid}: a restaurant company asking for £40,000. Revenue is £558,000. <b>Not real agent output.</b>", source="model", figure_check="passed"),
        red_flags=[RedFlag(text="MOCK model opinion: bank inflows are close to revenue.", source="model"), RedFlag(text="Added by the rules: needs a manual read.", source="system")],
        drafts=Drafts(decline_sentences=["MOCK: we cannot offer finance because the revenue is below the minimum."] if outcome == "Auto-decline" else [],
                      request_list=["MOCK: please send the last 6 months of bank statements."] if outcome == "Request more info" else []),
        audit={"mode": "mock", "run_time": "2026-11-27", "routing_reason": "MOCK reason the rules chose this.", "input_hashes": {"accounts.pdf": "abc123"}})

if __name__ == "__main__":
    out = Path(sys.argv[1]) / "results"; out.mkdir(parents=True, exist_ok=True)
    key = list(csv.DictReader(open("data/packs_master.csv", encoding="utf-8-sig")))[:8]
    for i, k in enumerate(key):
        o = EXPECT[k["expected_outcome"]]
        if i == 7: o = "Refer: senior review"          # one deliberate mismatch to see the 'Differs' chip
        (out / f"{k['pack_id']}.json").write_text(make(k["pack_id"], o).model_dump_json(indent=1), encoding="utf-8")
    print("wrote", len(key), "mock results to", out)