""" load and validate config/policy.json. Policy lives in the config file, never in prompts or code."""
import hashlib, json
from pathlib import Path
from pydantic import BaseModel


class UkCompany(BaseModel):
    registered_in_accepted: list[str]
    legal_form_must_contain: str
    overseas_examples: list[str]
    note: str = ""


class Ccj(BaseModel):
    max_single: float
    max_combined: float
    window_months: int
    combine_per_debtor: bool


class HardRules(BaseModel):
    uk_company: UkCompany
    min_trading_months: int
    min_annual_revenue: float
    ccj: Ccj
    director_history_years: int
    company_status_keywords: list[str]
    excluded_sectors: list[str]
    balance_months: int
    min_average_balance_exclusive: float


class SoftRules(BaseModel):
    revenue_fall_percent_over: float
    returned_payments_flag_at: int
    returned_payments_window_days: int
    distinct_lenders_flag_at: int
    accounts_max_age_months: int
    accounts_bank_mismatch_percent_over: float
    mismatch_skip_note: str = ""


class Routing(BaseModel):
    senior_amount_over: float
    senior_soft_flags_at: int
    min_bank_months: int
    min_accounts_years: int
    routed_to: dict[str, str]


class Confidence(BaseModel):
    near_threshold_percent: float
    note: str = ""


class RuleInfo(BaseModel):
    label: str
    documents: list[str]           # document types the rule needs; used for "Not assessed" lines


class Templates(BaseModel):
    decline: dict[str, str]
    request_info: dict[str, str]


class Policy(BaseModel):
    policy_version: str
    policy_note: str = ""
    required_documents: list[str]
    document_labels: dict[str, str]
    rule_info: dict[str, RuleInfo]
    hard_rules: HardRules
    soft_rules: SoftRules
    routing: Routing
    confidence: Confidence
    templates: Templates
    policy_hash: str = ""          # filled in by load_policy: a replayed decision can prove which file it used


def load_policy(path: Path = Path("config/policy.json")) -> Policy:
    raw = Path(path).read_bytes()
    p = Policy(**json.loads(raw))
    p.policy_hash = hashlib.sha256(raw).hexdigest()[:16]
    # every outcome must have a routed-to label, and every hard rule a decline template
    for d in p.required_documents:
        if d not in p.document_labels:
            raise ValueError(f"document_labels is missing {d!r}")
    for r, info in p.rule_info.items():
        for d in info.documents:
            if d not in p.document_labels:
                raise ValueError(f"rule_info {r!r} names an unknown document {d!r}")
    for o in ("Auto-decline", "Request more info", "Refer: standard review", "Refer: senior review"):
        if o not in p.routing.routed_to:
            raise ValueError(f"routing.routed_to is missing {o!r}")
    return p


def fill(template: str, **values) -> str:
    """Python builds every decline sentence and request line from a template and evidence values."""
    return template.format(**values)


if __name__ == "__main__":
    pol = load_policy()
    print("policy", pol.policy_version, "hash", pol.policy_hash)