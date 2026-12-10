""" the fixed output schema (validated; invalid results are rejected, not repaired)."""

import json
from pathlib import Path
from typing import Literal
from pydantic import BaseModel, model_validator

Outcome = Literal["Auto-decline", "Request more info", "Refer: standard review", "Refer: senior review"]
Confidence = Literal["high", "medium", "low"]
Status = Literal["pass", "fail", "unknown"]


class Evidence(BaseModel):
    document: str                 # e.g. "ST01/accounts.pdf"
    page: int | None = None       # PDF page position; 1 for CSV/JSON; model-reported and unchecked on scans
    quote: str | None = None
    page_check: Literal["confirmed", "not_checkable_scan", "not_applicable", "failed"] = "not_applicable"


class RuleResult(BaseModel):
    rule_id: str                  # e.g. "min_annual_revenue"
    kind: Literal["hard", "soft", "contradiction"]
    status: Status
    value: str | None = None      # the figure as shown to a human, e.g. "£140,000"
    threshold: str | None = None
    evidence: list[Evidence] = []
    note: str = ""

    @model_validator(mode="after")
    def fail_needs_evidence(self):
        if self.status == "fail" and not self.evidence:
            raise ValueError(f"{self.rule_id}: a failed rule must carry evidence")
        return self


class KeyFigure(BaseModel):
    name: str                     # revenue, profit, average_bank_balance, existing_debt, company_age, credit_score...
    value: str | None = None      # None = missing (never guessed)
    evidence: list[Evidence] = []


class Summary(BaseModel):
    text: str
    source: Literal["model", "template"]
    figure_check: Literal["passed", "failed_replaced_by_template", "not_run"] = "not_run"


class RedFlag(BaseModel):
    text: str
    source: Literal["model", "system"] = "model"   # "system" = added by Python (e.g. needs a manual read)
    evidence: list[Evidence] = []   # model-reported; recorded only, never changes routing


class Drafts(BaseModel):
    decline_sentences: list[str] = []      # Python templates; shown as DRAFT, not sent
    request_list: list[str] = []
    status: str = "DRAFT, not sent"


class PackResult(BaseModel):
    pack_id: str
    policy_version: str
    policy_hash: str
    outcome: Outcome
    routed_to: str
    confidence: Confidence
    confidence_reasons: list[str] = []
    hard_rules: list[RuleResult]
    soft_rules: list[RuleResult]
    contradictions: list[RuleResult] = []
    soft_flags: list[str] = []
    not_assessed: list[str] = []         # one line per check that could not be done: documents needed and why
    key_figures: list[KeyFigure] = []
    company_name: str | None = None       # shown on the page; set by Python from the documents, never sent to a model (names are removed from model text)
    company_number: str | None = None
    company_name_note: str | None = None  # e.g. the application form and Companies House record show different names
    company_name_evidence: list[Evidence] = []
    amount_requested: str | None = None   # how much the business wants to borrow, as shown on the page; None = not found (never guessed)
    amount_requested_evidence: list[Evidence] = []
    summary: Summary
    red_flags: list[RedFlag] = []
    drafts: Drafts = Drafts()
    audit: dict = {}

    @model_validator(mode="after")
    def outcome_matches_evidence(self):
        failed = [r for r in self.hard_rules if r.status == "fail"]
        if self.outcome == "Auto-decline":
            if not failed:
                raise ValueError("Auto-decline needs at least one failed hard rule")
            if len(self.drafts.decline_sentences) < 1:
                raise ValueError("Auto-decline needs a drafted decline sentence")
        elif failed:
            raise ValueError("a failed hard rule must give Auto-decline (or be downgraded to unknown before routing)")
        if self.outcome == "Request more info" and not self.drafts.request_list:
            raise ValueError("Request more info needs a drafted list of what is needed")
        if self.outcome == "Refer: senior review" and not (self.contradictions or len(self.soft_flags) >= 2 or self.audit.get("amount_over_limit")):
            raise ValueError("Senior review needs a contradiction, two or more soft flags, or an amount over the limit")
        return self


def read_json(path):
    """Read a saved JSON file. Results are now saved as UTF-8; older result files were saved in the Windows default encoding (cp1252),
    which cannot be read as UTF-8 once it holds a pound sign, so fall back to that."""
    b = Path(path).read_bytes()
    try:
        return json.loads(b.decode("utf-8-sig"))
    except UnicodeDecodeError:
        return json.loads(b.decode("cp1252"))