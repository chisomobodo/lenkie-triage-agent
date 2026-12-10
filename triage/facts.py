"""the facts bundle the rule engine reads. A fact is a value plus its evidence; None means missing."""

from datetime import date
from typing import Any, Literal
from pydantic import BaseModel
from models import Evidence


class Fv(BaseModel):
    value: Any = None
    ev: Evidence | None = None


class DirectorFact(BaseModel):
    name: str
    status: str | None = None          # "Current" / "Resigned" as printed
    ev: Evidence | None = None


class CcjFact(BaseModel):
    debtor: str                        # who the CCJ is against, as printed
    is_company: bool
    amount: float | None = None
    status: str | None = None          # "unsatisfied" / "satisfied" as printed
    judgment_date: date | None = None
    ev: Evidence | None = None


class DirectorCheck(BaseModel):
    director: str
    result_text: str | None = None     # e.g. "None recorded" or "Bankruptcy - 16 Nov 2023"
    ev: Evidence | None = None


class SectorFact(BaseModel):
    status: Literal["yes", "no", "unclear"] | None = None   # filled by the sector check (stage 3e)
    sector: str | None = None
    ev: Evidence | None = None
    source: str | None = None          # where the description came from: "application form" or "Companies House record"


class Facts(BaseModel):
    pack_id: str = ""
    application_date: Fv = Fv()
    amount_requested: Fv = Fv()
    names: dict[str, Fv] = {}          # source -> company name (application, companies_house, credit_report)
    numbers: dict[str, Fv] = {}        # source -> company number
    legal_form: Fv = Fv()
    registered_in: Fv = Fv()
    company_status: Fv = Fv()          # value = status text; ev.quote = its quote
    incorporation_date: Fv = Fv()
    directors: list[DirectorFact] = []
    accounts_type: str | None = None
    period_start: Fv = Fv()
    period_end: Fv = Fv()
    turnover_current: Fv = Fv()
    turnover_prior: Fv = Fv()
    profit_before_tax: Fv = Fv()
    total_borrowings: Fv = Fv()
    borrowing_lines: list[Evidence] = []          # evidence for EACH loan line that was added into total_borrowings
    month_end_balances: dict[str, float] = {}      # "2026-08-31" -> balance (sorted by key)
    month_end_evidence: dict[str, Evidence] = {}
    monthly_inflows: dict[str, float] = {}
    returned_payments: list[Evidence] = []         # already limited to the 90-day window by the bank step
    lender_evidence: dict[str, list[Evidence]] = {}
    hmrc_evidence: list[Evidence] = []
    ccjs: list[CcjFact] = []
    ccj_assessable: bool = False       # True only when the credit report was read and gave CCJs or a "none" statement
    director_checks: list[DirectorCheck] = []
    sector: SectorFact = SectorFact()
    company_credit_score: Fv = Fv()
    director_credit_scores: list[Fv] = []   # one per director, in report order; no names are kept here
    business_description: Fv = Fv()    # from the application form; read by the sector check (stage 3e)
    sic_description: Fv = Fv()         # the Companies House record's SIC description(s): used by the sector check ONLY when the form has no description
    bank_tags_ok: bool = True          # False when the bank statement was missing/unusable or its lines were not tagged


def sector_text(f: Facts):
    """The text the sector check reads, its evidence and where it came from. The application form always comes first;
    the Companies House SIC description is used only when the form has none. (None, None, None) if neither exists."""
    if f.business_description.value:
        return f.business_description.value, f.business_description.ev, "application form"
    if f.sic_description.value:
        return f.sic_description.value, f.sic_description.ev, "Companies House record"
    return None, None, None