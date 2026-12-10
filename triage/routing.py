""" routing and confidence. Plain Python; every number comes from config/policy.json.
The model never decides the outcome. Input: the facts, the rule results  and what is known about the pack as a whole.
Precedence:
  1 a confirmed hard-rule failure -> Auto-decline
  2 a required document missing/unreadable, too few bank months, one year of accounts, no revenue line -> Request more info
  3 a contradiction -> Refer: senior review
  4 amount over the limit, or enough soft flags -> Refer: senior review
  5 otherwise -> Refer: standard review
A failure only counts as confirmed if its evidence is trustworthy; otherwise it becomes 'unknown' and is referred."""
from typing import Literal
from pydantic import BaseModel
from facts import Facts
from models import RuleResult, Drafts, RedFlag, Summary, PackResult, Outcome, Confidence
from policy import Policy, fill
from rules import add_months, months_between, mismatch_diff, money


class PackState(BaseModel):
    """What the earlier stages know about the pack as a whole (built by the pack loader in stage 3d)."""
    missing_documents: list[str] = []        # required document types not received
    unreadable_documents: list[str] = []     # received but the model could not read them
    inconsistent_documents: list[str] = []   # received, but extraction stayed inconsistent after the retry (decision C)
    bank_months: int | None = None           # number of months of bank statements found
    accounts_years: int | None = None        # number of years of accounts found
    accounts_have_revenue_line: bool = True
    scan_documents: list[str] = []           # document types that were read as scans
    retried_documents: list[str] = []        # document types that needed a retry to give valid output
    bank_tags_disagree: bool = False         # model tags and keyword tags disagreed
    unlisted_lender: bool = False            # a lender not in config/lenders.json was counted
    second_read: dict[str, Literal["agree", "disagree", "not_run"]] = {}   # by rule id, for scan-only declines (decision B)


class Decision(BaseModel):
    outcome: Outcome
    routed_to: str
    confidence: Confidence
    confidence_reasons: list[str]
    hard_rules: list[RuleResult]
    soft_rules: list[RuleResult]
    contradictions: list[RuleResult]
    soft_flags: list[str]
    not_assessed: list[str]
    drafts: Drafts
    system_red_flags: list[RedFlag]
    audit: dict

    def to_pack_result(self, pack_id: str, pol: Policy, summary: Summary) -> PackResult:
        return PackResult(pack_id=pack_id, policy_version=pol.policy_version, policy_hash=pol.policy_hash, outcome=self.outcome,
                          routed_to=self.routed_to, confidence=self.confidence, confidence_reasons=self.confidence_reasons,
                          hard_rules=self.hard_rules, soft_rules=self.soft_rules, contradictions=self.contradictions,
                          soft_flags=self.soft_flags, not_assessed=self.not_assessed, summary=summary,
                          red_flags=self.system_red_flags, drafts=self.drafts, audit=self.audit)


# ------------------------------------------------------------------ helpers
def _downgrade(r: RuleResult, note: str) -> RuleResult:
    return r.model_copy(update={"status": "unknown", "note": (r.note + "; " if r.note else "") + note})


def _label(rule_id: str, pol: Policy) -> str:
    return pol.rule_info[rule_id].label


def _name(rule_id: str, pol: Policy) -> str:
    """Plain label for a rule id in reader-facing text (the id itself if the policy has no label for it)."""
    info = pol.rule_info.get(rule_id)
    return info.label if info else rule_id


def _doc_status(d: str, st: PackState) -> str:
    if d in st.missing_documents: return "not received"
    if d in st.unreadable_documents: return "received but could not be read"
    if d in st.inconsistent_documents: return "received but its extraction was inconsistent"
    return "received"


def _not_assessed_line(label: str, docs: list[str], reason: str, st: PackState, pol: Policy) -> str:
    need = ", ".join(f"{pol.document_labels[d]} ({_doc_status(d, st)})" for d in docs)
    return f"{label}: Not assessed. Needed: {need}. Reason: {(reason or 'reason not recorded').rstrip('.')}."


def near(value, threshold, pct) -> bool:
    return threshold != 0 and abs(value - threshold) / abs(threshold) * 100 <= pct


def near_threshold_reasons(f: Facts, pol: Policy) -> list[tuple[str, str]]:
    """Decisive figures within the tolerance of their threshold (decision G; changes the confidence label only).
    Returns (rule id, text) pairs so an Auto-decline can keep only the figures behind its own failure."""
    pct, out, h = pol.confidence.near_threshold_percent, [], pol.hard_rules
    rev = f.turnover_current.value
    if rev is not None and near(rev, h.min_annual_revenue, pct):
        out.append(("min_annual_revenue", f"revenue {money(rev)} is within {pct:g}% of the {money(h.min_annual_revenue)} minimum"))
    inc, app = f.incorporation_date.value, f.application_date.value
    if inc is not None and app is not None:
        n = months_between(inc, app)
        if near(n, h.min_trading_months, pct):
            out.append(("min_trading_months", f"{n} months trading is within {pct:g}% of the {h.min_trading_months}-month minimum"))
    if f.ccj_assessable and app is not None:
        cutoff, per = add_months(app, -h.ccj.window_months), {}
        for j in f.ccjs:
            if "unsatisfied" in (j.status or "").lower() and j.amount is not None and j.judgment_date is not None and j.judgment_date > cutoff:
                per.setdefault(j.debtor, []).append(j.amount)
                if near(j.amount, h.ccj.max_single, pct):
                    out.append(("ccj", f"a CCJ of {money(j.amount)} is within {pct:g}% of the {money(h.ccj.max_single)} limit"))
        for amounts in per.values():
            if len(amounts) > 1 and near(sum(amounts), h.ccj.max_combined, pct):
                out.append(("ccj", f"CCJs totalling {money(sum(amounts))} are within {pct:g}% of the {money(h.ccj.max_combined)} limit"))
    cur, pri = rev, f.turnover_prior.value
    if cur is not None and pri is not None and pri > 0 and near((pri - cur) / pri * 100, pol.soft_rules.revenue_fall_percent_over, pct):
        out.append(("revenue_fall", f"revenue fall is within {pct:g}% of the {pol.soft_rules.revenue_fall_percent_over:g}% limit"))
    d = mismatch_diff(f, pol)
    if d is not None and near(d, pol.soft_rules.accounts_bank_mismatch_percent_over, pct):
        out.append(("accounts_bank_mismatch", f"accounts-vs-bank gap of {d:.1f}% is within {pct:g}% of the {pol.soft_rules.accounts_bank_mismatch_percent_over:g}% limit"))
    amt = f.amount_requested.value
    if amt is not None and near(amt, pol.routing.senior_amount_over, pct):
        out.append(("amount", f"amount {money(amt)} is within {pct:g}% of the {money(pol.routing.senior_amount_over)} senior-review limit"))
    return out


def confirm_failures(hard: list[RuleResult], st: PackState, pol: Policy):
    """Decision B and the evidence rules: a failed rule stays a failure only if its evidence is trustworthy.
    Returns (hard rules with untrustworthy failures turned into 'unknown', low-confidence reasons, list of downgraded rule ids)."""
    out, low, down = [], [], []
    for r in hard:
        if r.status != "fail":
            out.append(r); continue
        bad_docs = [d for d in pol.rule_info[r.rule_id].documents if d in st.inconsistent_documents or d in st.unreadable_documents]
        if any(e.page_check == "failed" for e in r.evidence):
            msg = "the cited page did not show the figure"
        elif bad_docs:
            msg = "a source document was unreadable or its extraction was inconsistent"
        elif all(e.page_check == "not_checkable_scan" for e in r.evidence):
            sr = st.second_read.get(r.rule_id, "not_run")
            if sr == "agree":
                out.append(r); continue
            msg = "it rests only on a scanned document and the second read " + ("disagreed" if sr == "disagree" else "was not run")
        else:
            out.append(r); continue
        out.append(_downgrade(r, f"failure not confirmed, referred instead of declined: {msg}"))
        low.append(f"{_label(r.rule_id, pol)}: failure not confirmed ({msg})")
        down.append(r.rule_id)
    return out, low, down


def decline_sentences(failed: list[RuleResult], pol: Policy) -> list[str]:
    out = []
    for r in failed:
        e = r.evidence[0]
        thr = str(pol.hard_rules.director_history_years) if r.rule_id == "director_history" else r.threshold
        out.append(fill(pol.templates.decline[r.rule_id], value=r.value, threshold=thr, document=e.document, page=e.page if e.page is not None else "unknown"))
    return out


def request_lines(st: PackState, pol: Policy) -> list[str]:
    t, L, out = pol.templates.request_info, pol.document_labels, []
    for d in pol.required_documents:
        if d in st.missing_documents:
            out.append(fill(t["missing_document"], value=L[d]))
        elif d in st.unreadable_documents:
            out.append(fill(t["unreadable_document"], value=L[d]))
    ok = lambda d: d not in st.missing_documents and d not in st.unreadable_documents
    if ok("bank_statements") and st.bank_months is not None and st.bank_months < pol.routing.min_bank_months:
        out.append(fill(t["bank_months"], value=st.bank_months, threshold=pol.routing.min_bank_months))
    if ok("accounts"):
        if st.accounts_years is not None and st.accounts_years < pol.routing.min_accounts_years:
            out.append(t["one_year_accounts"])
        if not st.accounts_have_revenue_line:
            out.append(t["no_revenue_line"])
    return out


# ------------------------------------------------------------------ the decision
def route(f: Facts, results: dict, st: PackState, pol: Policy) -> Decision:
    hard, low, downgraded = confirm_failures(results["hard"], st, pol)
    soft, contra = results["soft"], results["contradictions"]
    soft_flags = [r.rule_id for r in soft if r.status == "fail"]
    amt = f.amount_requested.value
    amount_over = amt is not None and amt > pol.routing.senior_amount_over
    failed = [r for r in hard if r.status == "fail"]
    request = request_lines(st, pol)
    contradicted = [r.rule_id for r in contra if r.status == "fail"]

    if failed:
        outcome, why = "Auto-decline", "confirmed hard-rule failure: " + ", ".join(_name(r.rule_id, pol) for r in failed)
    elif request:
        outcome, why = "Request more info", "; ".join(request)
    elif contradicted:
        outcome, why = "Refer: senior review", "contradiction: " + ", ".join(_name(c, pol) for c in contradicted)
    elif amount_over:
        outcome, why = "Refer: senior review", f"amount {money(amt)} is over {money(pol.routing.senior_amount_over)}"
    elif len(soft_flags) >= pol.routing.senior_soft_flags_at:
        outcome, why = "Refer: senior review", f"{len(soft_flags)} soft flags: " + ", ".join(_name(c, pol) for c in soft_flags)
    else:
        outcome, why = "Refer: standard review", "no confirmed hard failure, contradiction or senior trigger"

    # ---- "Not assessed" lines: every check that could not be done, with the documents it needed
    na = [_not_assessed_line(_label(r.rule_id, pol), pol.rule_info[r.rule_id].documents, r.note, st, pol)
          for r in hard + soft + contra if r.status == "unknown"]
    if amt is None:
        na.append(_not_assessed_line("Amount requested", ["application_form"], "no amount found", st, pol))

    # ---- confidence: how sure we are of THIS outcome (decisions 21, 44, 45); the label never changes the outcome
    scan_txt = lambda docs: "scanned document read by the model: " + ", ".join(pol.document_labels[d] for d in docs)
    retry_txt = lambda docs: "a retry was needed for: " + ", ".join(pol.document_labels[d] for d in docs)
    near_all = near_threshold_reasons(f, pol)
    if outcome == "Auto-decline":
        # decision 45: only the evidence behind the deciding failure counts; unknown rules elsewhere are listed but do not lower it
        low = []
        deciding = {d for r in failed for d in pol.rule_info[r.rule_id].documents}
        med = []
        if st.scan_documents and deciding & set(st.scan_documents): med.append(scan_txt([d for d in st.scan_documents if d in deciding]))
        if st.retried_documents and deciding & set(st.retried_documents): med.append(retry_txt([d for d in st.retried_documents if d in deciding]))
        med += [t for rid, t in near_all if rid in {r.rule_id for r in failed}]
    elif outcome == "Request more info":
        # decision 45: only how certain the request is; rules left unknown by the missing document are ignored
        low = []
        med = ([scan_txt(st.scan_documents)] if st.scan_documents else []) + ([retry_txt(st.retried_documents)] if st.retried_documents else [])
    else:
        unk_hard = [_label(r.rule_id, pol) for r in hard if r.status == "unknown" and r.rule_id not in downgraded]
        if unk_hard: low.append("hard rule not assessed: " + ", ".join(unk_hard))
        if st.inconsistent_documents: low.append("extraction stayed inconsistent for: " + ", ".join(pol.document_labels[d] for d in st.inconsistent_documents))
        if any(e.page_check == "failed" for r in hard + soft + contra for e in r.evidence): low.append("a cited-page check failed")
        if amt is None: low.append("amount requested not found")
        med = []
        if st.scan_documents: med.append(scan_txt(st.scan_documents))
        if st.retried_documents: med.append(retry_txt(st.retried_documents))
        if st.bank_tags_disagree: med.append("bank line tagging was uncertain (model and keyword tags disagreed, or lines could not be tagged)")
        if st.unlisted_lender: med.append("a lender not on the lender list was counted")
        med += [t for _, t in near_all]
        med += [f"{_label(r.rule_id, pol)} was not done" for r in contra if r.status == "unknown"]
        med += [f"{_label(r.rule_id, pol)} was not assessed" for r in soft if r.status == "unknown"]
    confidence = "low" if low else "medium" if med else "high"

    red = [RedFlag(source="system", text=f"System note: {pol.document_labels[d]} needs a manual read (extraction stayed inconsistent after a retry)") for d in st.inconsistent_documents]
    if f.sector.status == "unclear":
        red.append(RedFlag(source="system", text="System note: the business description was unclear for the excluded-sector check; an analyst should judge it", evidence=[f.sector.ev] if f.sector.ev else []))

    return Decision(
        outcome=outcome, routed_to=pol.routing.routed_to[outcome], confidence=confidence, confidence_reasons=low + med,
        hard_rules=hard, soft_rules=soft, contradictions=contra, soft_flags=soft_flags, not_assessed=na,
        drafts=Drafts(decline_sentences=decline_sentences(failed, pol) if outcome == "Auto-decline" else [],
                      request_list=request if outcome == "Request more info" else []),
        system_red_flags=red,
        audit={"amount_over_limit": amount_over, "routing_reason": why, "downgraded_rules": downgraded, "soft_flag_count": len(soft_flags)})