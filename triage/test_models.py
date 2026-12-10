
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).parent))
from pydantic import ValidationError
from policy import load_policy, fill
from models import PackResult, RuleResult, Evidence, Summary, Drafts

pol = load_policy()
assert pol.hard_rules.min_annual_revenue == 150000 and pol.routing.senior_amount_over == 100000
print("policy loads:", pol.policy_version, pol.policy_hash)

# every template formats with sample values and mentions no unknown field
vals = dict(value="X", threshold="Y", document="D", page=1)
for k, t in {**pol.templates.decline, **pol.templates.request_info}.items():
    assert fill(t, **vals), k
print("all", len(pol.templates.decline) + len(pol.templates.request_info), "templates format correctly")
print("sample:", fill(pol.templates.decline["min_annual_revenue"], value="£140,000", threshold="£150,000", document="accounts", page=3))

ev = [Evidence(document="DC03/accounts.pdf", page=3, quote="Turnover 140,000", page_check="not_checkable_scan")]
fail = RuleResult(rule_id="min_annual_revenue", kind="hard", status="fail", value="£140,000", threshold="£150,000", evidence=ev)
ok = RuleResult(rule_id="min_annual_revenue", kind="hard", status="pass", value="£558,000", threshold="£150,000", evidence=ev)
base = dict(pack_id="T", policy_version=pol.policy_version, policy_hash=pol.policy_hash, confidence="high",
            summary=Summary(text="x", source="template"), soft_rules=[])


def rejected(**kw):
    try:
        PackResult(**{**base, **kw}); return False
    except ValidationError:
        return True


good = PackResult(**base, outcome="Auto-decline", routed_to=pol.routing.routed_to["Auto-decline"], hard_rules=[fail],
                  drafts=Drafts(decline_sentences=["Declined: ..."]))
assert good.outcome == "Auto-decline"
assert rejected(outcome="Auto-decline", routed_to="x", hard_rules=[ok], drafts=Drafts(decline_sentences=["s"]))      # decline without a failed rule
assert rejected(outcome="Auto-decline", routed_to="x", hard_rules=[fail])                                           # decline without a drafted sentence
assert rejected(outcome="Refer: standard review", routed_to="x", hard_rules=[fail])                                 # failed rule but not declined
assert rejected(outcome="Request more info", routed_to="x", hard_rules=[ok])                                        # request with no list
assert rejected(outcome="Refer: senior review", routed_to="x", hard_rules=[ok])                                     # senior with no reason
assert rejected(outcome="Maybe", routed_to="x", hard_rules=[ok])                                                    # invalid outcome
assert rejected(outcome="Refer: standard review", routed_to="x", hard_rules=[ok], confidence="certain")            # invalid confidence
try:
    RuleResult(rule_id="r", kind="hard", status="fail"); raise SystemExit("FAIL: a failed rule without evidence was accepted")
except ValidationError:
    pass
assert PackResult(**base, outcome="Refer: standard review", routed_to="Credit analyst", hard_rules=[ok])
print("schema accepts valid results and rejects 8 kinds of invalid result")
print("ALL STAGE 3a CHECKS PASSED (offline, not run on the API)")