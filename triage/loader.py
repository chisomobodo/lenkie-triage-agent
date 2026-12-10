""" load one pack into the Facts and PackState that the rules and routing read.

REPLAY mode (the 35 test packs, no API calls): each reader runs its normal checks, but instead of calling the model it
reads the model's SAVED answer from outputs/ (<pack>_<reader>_attemptN.json). If a saved answer is missing it stops with
'needs a live run' and never guesses. Live mode (new packs) is a later step and is not built yet.
Plain Python throughout: no model decides anything here."""
import hashlib, json, sys
from calendar import monthrange
from contextlib import contextmanager
from datetime import date
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "extraction"))   # the readers live in extraction/
sys.path.insert(0, str(Path(__file__).resolve().parent))

import json_readers, llm_common, common, accounts_pdf, credit_pdf, bank_pdf, bank_extract, bank_tags, ch_record, application_form   # noqa: E402
from common import pdate, page_texts                                                                     # noqa: E402
from facts import Facts, Fv, DirectorFact, CcjFact, DirectorCheck                                         # noqa: E402
from models import Evidence                                                                              # noqa: E402
from routing import PackState                                                                            # noqa: E402

REQUIRED = ["application_form", "companies_house_record", "accounts", "bank_statements", "credit_report"]
KIND = {"submit_accounts": "accounts", "submit_credit_report": "credit", "submit_company_record": "ch",
        "submit_application": "app", "submit_statement": "bank"}


class NeedsLive(Exception):
    """A saved model answer is missing, so this step needs a live (API) run."""


class Replay:
    def __init__(self, out_dir):
        self.out, self.n = Path(out_dir), {}

    def load(self, name, expect=None):
        """expect = the stamp (model + prompt fingerprint) the answer must carry. A saved answer made with a different prompt or model
        is refused like a missing one (decision 43). Answers saved before stamps existed (legacy) are accepted."""
        p = self.out / f"{name}.json"
        if not p.exists():
            raise NeedsLive(name)
        d = json.load(open(p))
        if expect and llm_common.is_stale(d.get("usage", {}), expect):
            raise NeedsLive(f"{name} (saved with a different prompt or model)")
        return d["raw"], d.get("usage", {})

    def load_tags(self, name):
        return self.load(name, llm_common.stamp(bank_tags.TOOL, bank_tags.PROMPT))

    def reset(self, pack, kind):
        self.n[(pack, kind)] = 0

    def call_tool(self, pdf_path, tool, prompt, extra="", max_tokens=0):
        pack, kind = Path(pdf_path).parent.name, KIND[tool["name"]]
        self.n[(pack, kind)] = self.n.get((pack, kind), 0) + 1
        return self.load(f"{pack}_{kind}_attempt{self.n[(pack, kind)]}", llm_common.stamp(tool, prompt))


@contextmanager
def replaying(rp: Replay):
    """Swap each reader's model call for the saved answer, and switch off saving, for the duration of the block."""
    changed = []
    for m in (common, accounts_pdf, credit_pdf, bank_pdf, application_form):
        for attr, fn in (("call_tool", rp.call_tool), ("save_attempt", lambda *a, **k: None)):
            if hasattr(m, attr):
                changed.append((m, attr, getattr(m, attr)))
                setattr(m, attr, fn)
    try:
        yield
    finally:
        for m, attr, old in changed:
            setattr(m, attr, old)


# ------------------------------------------------------------------ small helpers
def text_layer(path: Path) -> str:
    """digital (every page has text), scan (none has), mixed. Decided from the PDF itself, never from the file name.
    If the text cannot be checked at all, the file is treated as a scan (the safer side)."""
    if path.suffix.lower() != ".pdf":
        return "not_applicable"
    texts = page_texts(path)
    if texts is None:
        return "scan"
    have = [bool(t.strip()) for t in texts]
    return "digital" if all(have) else "scan" if not any(have) else "mixed"


def page_check_for(layer: str) -> str:
    return {"digital": "confirmed", "scan": "not_checkable_scan", "mixed": "not_checkable_scan"}.get(layer, "not_applicable")


def ev(item, doc, pc) -> Evidence | None:
    """Evidence from any extracted item (has document, page, quote). The document name falls back to the file we read."""
    if item is None:
        return None
    return Evidence(document=getattr(item, "document", None) or doc, page=getattr(item, "page", None),
                    quote=getattr(item, "quote", None), page_check=pc)


def fv(value, item, doc, pc) -> Fv:
    return Fv(value=value, ev=ev(item, doc, pc))


def file_hash(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()[:16]


# ------------------------------------------------------------------ readers
def read_documents(data: Path, pack: str, found: dict, rp: Replay):
    """Runs each reader (replayed) on the file intake found for that document type."""
    results, needs = {}, []
    for t in REQUIRED:
        if t not in found:
            continue
        path = data / "packs" / pack / found[t][0]
        try:
            if t == "application_form":
                rp.reset(pack, "app"); res = application_form.extract(path, pack)
            elif t == "companies_house_record" and path.suffix.lower() == ".json":
                res = json_readers.read_ch_json(path, pack)
            elif t == "credit_report" and path.suffix.lower() == ".json":
                res = json_readers.read_credit_json(path, pack)
            elif t == "companies_house_record":
                rp.reset(pack, "ch")
                res = common.extract_with_model(path, pack, "ch", ch_record.TOOL, ch_record.PROMPT, ch_record.CompanyRecord, ch_record.checks, ch_record.items)
            elif t == "accounts":
                rp.reset(pack, "accounts"); res = accounts_pdf.extract(path, pack)
            elif t == "credit_report":
                rp.reset(pack, "credit"); res = credit_pdf.extract(path, pack)
            else:   # bank statements
                if path.suffix.lower() == ".csv":
                    st = bank_extract.parse_csv(path)
                    probs = bank_extract.check_running_balance(st)
                    res = {"status": "ok", "statement": st} if not probs else {"status": "inconsistent", "problems": probs}
                else:
                    rp.reset(pack, "bank"); res = bank_pdf.extract_pdf(path, pack)
        except NeedsLive as e:
            needs.append(f"{t}: saved answer {e} not found"); continue
        results[t] = res
    return results, needs


def tag_bank(pack: str, st, rp: Replay):
    """Bank line tagging (model tags, Python counts). Replay reads saved tag answers."""
    txns = [t.model_dump() for t in st.txns]
    descs = sorted({t["description"] for t in txns if bank_tags.taggable(t)})
    known, amb = bank_tags.load_lenders()
    tagmap, problems = bank_tags.tag_descriptions(descs, pack=pack, replay=rp.load_tags)
    summary = bank_tags.summarise(txns, tagmap, known, amb)
    return summary, problems


# ------------------------------------------------------------------ facts and pack state (pure functions, tested offline)
def build_facts(pack: str, results: dict, docs: dict, layers: dict, tag_summary: dict | None) -> Facts:
    """results: reader results by document type; docs: document name by type (e.g. 'ST01/accounts.pdf');
    layers: text layer by type; tag_summary: bank_tags.summarise output, or None if not available."""
    f = Facts(pack_id=pack)
    pc = {t: page_check_for(layers.get(t, "not_applicable")) for t in REQUIRED}
    ok = {t: r for t, r in results.items() if r.get("status") == "ok"}

    if "application_form" in ok:
        o, d, p = ok["application_form"]["obj"], docs["application_form"], pc["application_form"]
        f.application_date = fv(pdate(o.application_date.text), o.application_date, d, p)
        f.amount_requested = fv(o.amount_requested.value, o.amount_requested, d, p)
        f.names["application"] = fv(o.company_name.text, o.company_name, d, p)
        f.numbers["application"] = fv(o.company_number.text, o.company_number, d, p)
        f.business_description = fv(o.business_description.text, o.business_description, d, p)

    if "companies_house_record" in ok:
        o, d, p = ok["companies_house_record"]["obj"], docs["companies_house_record"], pc["companies_house_record"]
        f.names["companies_house"] = fv(o.company_name.text, o.company_name, d, p)
        f.numbers["companies_house"] = fv(o.company_number.text, o.company_number, d, p)
        f.legal_form = fv(o.legal_form.text, o.legal_form, d, p)
        f.registered_in = fv(o.registered_in.text, o.registered_in, d, p)
        f.company_status = fv(o.company_status.text, o.company_status, d, p)
        f.incorporation_date = fv(pdate(o.incorporation_date.text), o.incorporation_date, d, p)
        f.sic_description = fv(o.sic_descriptions.text, o.sic_descriptions, d, p)
        f.directors = [DirectorFact(name=x.name, status=x.status, ev=ev(x, d, p)) for x in o.directors]

    if "accounts" in ok:
        a, d, p = ok["accounts"]["acc"], docs["accounts"], pc["accounts"]
        f.accounts_type = a.accounts_type
        # the accounts reader records no page for the period dates, so their evidence names the document only
        doc_only = Evidence(document=d, page=None, quote=None, page_check=p)
        f.period_start, f.period_end = Fv(value=a.period_start, ev=doc_only), Fv(value=a.period_end, ev=doc_only)
        f.turnover_current = fv(a.turnover_current.value, a.turnover_current, d, p)
        f.turnover_prior = fv(a.turnover_prior.value, a.turnover_prior, d, p)
        f.profit_before_tax = fv(a.profit_before_tax_current.value, a.profit_before_tax_current, d, p)
        loan = a.loans_within_1yr_current if a.loans_within_1yr_current.value is not None else a.loans_after_1yr_current
        f.total_borrowings = fv(accounts_pdf.total_borrowings(a), loan, d, p)
        f.borrowing_lines = [ev(x, d, p) for x in (a.loans_within_1yr_current, a.loans_after_1yr_current) if x.value is not None]

    if "bank_statements" in ok:
        st, d, p = ok["bank_statements"]["statement"], docs["bank_statements"], pc["bank_statements"]
        m = bank_extract.compute_metrics(st)
        f.month_end_balances, f.monthly_inflows = m["month_end_balances"], m["monthly_inflows"]
        last = {}
        for t in st.txns:      # evidence for each month-end balance = the last transaction of that month
            last[date(t.date.year, t.date.month, monthrange(t.date.year, t.date.month)[1]).isoformat()] = t
        f.month_end_evidence = {k: Evidence(document=f"{pack}/{t.source_file}", page=t.page,
                                            quote=f"{t.date} {t.description} balance {t.balance:,.2f}", page_check=p) for k, t in last.items()}
        if tag_summary is not None:
            E = lambda e: Evidence(document=f"{pack}/{e['document']}", page=e["page"], quote=f"{e['date']} {e['description']}", page_check=p)
            f.returned_payments = [E(e) for e in tag_summary["bounced_evidence"]]
            f.lender_evidence = {n: [E(e) for e in evs] for n, evs in tag_summary["lender_evidence"].items()}
            f.hmrc_evidence = [E(e) for e in tag_summary["hmrc_evidence"]]
    f.bank_tags_ok = "bank_statements" in ok and tag_summary is not None

    if "credit_report" in ok:
        cr, d, p = ok["credit_report"]["cr"], docs["credit_report"], pc["credit_report"]
        f.names["credit_report"] = Fv(value=cr.company_name, ev=Evidence(document=d, page=None, quote=None, page_check=p))
        f.numbers["credit_report"] = Fv(value=cr.company_number, ev=Evidence(document=d, page=None, quote=None, page_check=p))
        f.ccjs = [CcjFact(debtor=c.against, is_company=credit_pdf.against_type(c, cr) == "company", amount=c.amount, status=c.status,
                          judgment_date=c.judgment_date, ev=ev(c, d, p)) for c in cr.ccjs]
        f.company_credit_score = fv(cr.company_score.value, cr.company_score, d, p)
        f.director_credit_scores = [fv(x.score, x, d, p) for x in cr.director_scores]
        f.ccj_assessable = True        # the reader only returns 'ok' with a CCJ list or a printed no-CCJ statement
        f.director_checks = [DirectorCheck(director=c.director, result_text=c.result_text, ev=ev(c, d, p)) for c in cr.director_checks]
    return f


def build_state(intake: dict, results: dict, layers: dict, f: Facts, tag_summary: dict | None, tag_problems: list) -> PackState:
    pl, files = intake["pack_level"], intake["files"]
    unreadable_by_name = {r["name_type"] for r in files if r["status"] == "unreadable" and r.get("name_type") in REQUIRED}
    unreadable = set(unreadable_by_name) | {t for t, r in results.items() if r.get("status") == "unreadable"}
    missing = [t for t in pl["missing"] if t not in unreadable]
    inconsistent = [t for t, r in results.items() if r.get("status") == "inconsistent"]
    st = PackState(missing_documents=missing, unreadable_documents=sorted(unreadable), inconsistent_documents=inconsistent)
    if "bank_statements" in results and results["bank_statements"].get("status") == "ok":
        st.bank_months = bank_extract.compute_metrics(results["bank_statements"]["statement"])["months"]
    if "accounts" in results and results["accounts"].get("status") == "ok":
        cur, pri = f.turnover_current.value, f.turnover_prior.value
        st.accounts_have_revenue_line = cur is not None
        st.accounts_years = None if cur is None else (2 if pri is not None else 1)
    st.scan_documents = [t for t in REQUIRED if layers.get(t) in ("scan", "mixed")]
    st.retried_documents = [t for t, r in results.items() if r.get("attempts", 1) > 1]
    flags = (tag_summary or {}).get("flags", [])
    st.bank_tags_disagree = bool(tag_problems) or any(x.startswith("model says") or "could not be tagged" in x for x in flags)
    st.unlisted_lender = any("not in the known-lender list" in x for x in flags)
    return st


# ------------------------------------------------------------------ one pack
class Loaded:
    def __init__(self, pack, facts, state, needs_live, notes, hashes, usage):
        self.pack, self.facts, self.state, self.needs_live, self.notes, self.hashes, self.usage = pack, facts, state, needs_live, notes, hashes, usage


def load_pack(data: Path, pack: str, out_dir="outputs", mode="replay") -> Loaded:
    if mode != "replay":
        raise NotImplementedError("live mode is a later step (stage 3d, part 3)")
    rp = Replay(out_dir)
    intake_path = Path(out_dir) / f"{pack}_intake.json"
    if not intake_path.exists():
        return Loaded(pack, None, None, [f"intake: saved file {intake_path.name} not found"], [], {}, {})
    intake = json.load(open(intake_path))
    found = intake["pack_level"]["found"]
    notes = list(intake["pack_level"].get("flags", []))
    notes += [f"duplicate {t}: {names}" for t, names in intake["pack_level"].get("duplicates", {}).items()]
    docs = {t: f"{pack}/{names[0]}" for t, names in found.items()}
    layers = {t: text_layer(data / "packs" / pack / names[0]) for t, names in found.items()}
    with replaying(rp):
        results, needs = read_documents(data, pack, found, rp)
        tag_summary, tag_problems = None, []
        if results.get("bank_statements", {}).get("status") == "ok":
            try:
                tag_summary, tag_problems = tag_bank(pack, results["bank_statements"]["statement"], rp)
            except NeedsLive as e:
                needs.append(f"bank tagging: saved answer {e} not found")
    facts = build_facts(pack, results, docs, layers, tag_summary)
    state = build_state(intake, results, layers, facts, tag_summary, tag_problems)
    notes += [f"{t}: reader status {r['status']}: {r.get('problems') or r.get('reason', '')}" for t, r in results.items() if r["status"] != "ok"]
    notes += (tag_summary or {}).get("flags", []) + [f"tagging problem: {x}" for x in tag_problems]
    hashes = {p.name: file_hash(p) for p in sorted((data / "packs" / pack).iterdir()) if p.is_file()}
    usage = {t: r.get("usage", {}) for t, r in results.items()}
    return Loaded(pack, facts, state, needs, notes, hashes, usage)