""" triage a NEW uploaded pack (the demo's "upload a pack" step).
Approved design (decisions 1-5, 27 Nov 2026): reuse the existing readers; do not rewrite the loader.
  1. Check the upload (file types, number, size, names). Copy it to uploads/packs/UP_xxxxxxxx (kept apart from the 35 test packs in
     data/packs). The name is a hash of the contents:
     the same upload gets the same name, so answers already saved for it are reused and not paid for twice.
  2. Plan: count the model calls (free). Refuse if the plan is over the cap.
  3. Live (only with --live and --confirm-synthetic): intake, readers and bank tagging call the model ONLY where a saved answer is
     missing; then the normal pipeline runs (sector check, rules, second read, routing, summary). A hard cap on model calls is enforced.
  4. Any failure ends as "Request more info" or a referral produced by the normal routing, or as a clear error: never a decline by accident.
"""
import hashlib, json, re, shutil, sys
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import loader                                                   # also puts extraction/ on the path
import bank_extract, bank_tags, intake, llm_common, run_packs   # noqa: E402
from policy import load_policy                                  # noqa: E402
from audit_log import log_run                                   # noqa: E402
from model_steps import Steps, NeedsLive, run_sector            # noqa: E402
from second_read import call_names                              # noqa: E402
from facts import sector_text                                 # noqa: E402
from rules import evaluate                                      # noqa: E402

ALLOWED = {".pdf", ".csv", ".json"}
MAX_FILES, MAX_MB, DEFAULT_CAP = 10, 15, 40     # DEFAULT_CAP is a placeholder: set it after seeing real usage on new packs
READER = {"app": loader.application_form, "ch": loader.ch_record, "accounts": loader.accounts_pdf, "bank": loader.bank_pdf, "credit": loader.credit_pdf}
KIND_OF_DOC = {"application_form": "app", "companies_house_record": "ch", "accounts": "accounts", "bank_statements": "bank", "credit_report": "credit"}


# ------------------------------------------------------------------ 1. the upload
def safe_name(name: str) -> str:
    """File name only (no folders), plain characters only."""
    base = Path(str(name).replace("\\", "/")).name
    return re.sub(r"[^A-Za-z0-9._ -]", "_", base).strip(". ") or "file"


def validate_upload(files, max_files=MAX_FILES, max_mb=MAX_MB) -> list[str]:
    files = [Path(f) for f in files]
    if not files:
        return ["no files were uploaded"]
    probs = []
    if len(files) > max_files:
        probs.append(f"too many files ({len(files)}; the limit is {max_files})")
    names = [safe_name(f.name) for f in files]
    for n in {n for n in names if names.count(n) > 1}:
        probs.append(f"two files have the same name: {n}")
    for f, n in zip(files, names):
        if f.suffix.lower() not in ALLOWED:
            probs.append(f"{n}: file type not accepted (only PDF, CSV and JSON)")
        elif not f.is_file():
            probs.append(f"{n}: not a file")
        elif f.stat().st_size == 0:
            probs.append(f"{n}: the file is empty")
        elif f.stat().st_size > max_mb * 1024 * 1024:
            probs.append(f"{n}: too large (the limit is {max_mb} MB)")
    return probs


def pack_id_for(files) -> str:
    """Same files (names and contents) -> same id, whatever order they come in."""
    h = hashlib.sha256()
    for f in sorted((Path(f) for f in files), key=lambda p: safe_name(p.name)):
        h.update(safe_name(f.name).encode() + b"\0" + f.read_bytes() + b"\0")
    return "UP_" + h.hexdigest()[:8]


def stage_pack(files, pid: str, data: Path) -> Path:
    dest = Path(data) / "packs" / pid
    dest.mkdir(parents=True, exist_ok=True)
    for f in files:
        shutil.copyfile(f, dest / safe_name(Path(f).name))
    return dest


def clear_pack(pid: str, out_dir):
    """--no-cache: forget every saved answer of this pack."""
    out = Path(out_dir)
    for p in list(out.glob(f"{pid}_*")) + [out / "results" / f"{pid}.json"]:
        if p.is_file():
            p.unlink()


def intake_stamp() -> dict:
    return llm_common.stamp(intake.TOOL, intake.PROMPT)


def intake_stale(path) -> bool:
    """The saved intake sorting was made with a different prompt or model (older files without a stamp are accepted)."""
    return llm_common.is_stale(json.load(open(path)).get("stamp") or {}, intake_stamp())


# ------------------------------------------------------------------ 2. plan (free)
def plan_calls(pid: str, data, out_dir, pol) -> dict:
    """Count the model calls a live run would make. Exact when the extraction answers are already saved; otherwise an estimate
    (retries and second reads can add more; the cap is what really limits spending)."""
    data, out = Path(data), Path(out_dir)
    def have(n, mod=None):
        """an answer is saved AND (if it carries a stamp) was made with the current prompt and model"""
        f = out / f"{n}.json"
        if not f.exists():
            return False
        return not (mod and llm_common.is_stale(json.load(open(f)).get("usage", {}), llm_common.stamp(mod.TOOL, mod.PROMPT)))
    ld = loader.load_pack(data, pid, out_dir)
    if not ld.needs_live:                                   # everything extracted is saved: count the rest exactly
        steps = [f"{pid}_{n}" for n in ("sector_1", "sector_2", "review_1") if not have(f"{pid}_{n}")]
        if not sector_text(ld.facts)[0]:        # no description on the form or in the Companies House record: the sector check makes no model call (it stays 'unclear')
            steps = [n for n in steps if "sector" not in n]
        sr, exact = [], True
        try:
            ld.facts.sector, _ = run_sector(pid, ld.facts, pol, Steps(out_dir, live=False))
            sr = [n for n in call_names(pid, ld.facts, pol, evaluate(ld.facts, pol)["hard"], data) if not have(n)]
        except NeedsLive:
            exact = False                                   # second reads can only be counted once the sector reads exist
        return {"intake": 0, "readers": 0, "tagging": 0, "sector": sum("sector" in n for n in steps), "review": sum("review" in n for n in steps),
                "second_reads": len(sr), "total": len(steps) + len(sr), "exact": exact,
                "notes": [] if exact else ["second reads (only if a failing rule rests on a scanned page) cannot be counted yet"]}
    files = sorted(f for f in (data / "packs" / pid).iterdir() if f.is_file())
    intake_saved = (out / f"{pid}_intake.json").exists() and not intake_stale(out / f"{pid}_intake.json")
    n_intake = 0 if intake_saved else len(files)
    if intake_saved:
        found = json.load(open(out / f"{pid}_intake.json"))["pack_level"]["found"]
        n_read = sum(1 for t, names in found.items() if not names[0].lower().endswith((".csv", ".json")) and not have(f"{pid}_{KIND_OF_DOC.get(t, t)}_attempt1", READER.get(KIND_OF_DOC.get(t, t))))
    else:
        n_read = sum(1 for f in files if f.suffix.lower() == ".pdf")
    n_tag, notes = 1, ["bank statement lines to tag cannot be counted exactly yet (at least 1 call)"]
    for f in files:
        if f.suffix.lower() == ".csv":
            try:
                st = bank_extract.parse_csv(f)
                descs = {t.description for t in st.txns if bank_tags.taggable(t.model_dump())}
                n_tag, notes = (0 if have(f"{pid}_tags_0_attempt1", bank_tags) else -(-len(descs) // bank_tags.CHUNK)), []
                break
            except Exception:
                pass
    total = n_intake + n_read + n_tag + 3
    return {"intake": n_intake, "readers": n_read, "tagging": n_tag, "sector": 2, "review": 1, "second_reads": 0, "total": total, "exact": False,
            "notes": notes + ["retries and second reads (only if a failing rule rests on a scanned page) can add calls"]}


# ------------------------------------------------------------------ 3. live: call the model only where no answer is saved
class HybridRp(loader.Replay):
    """Like Replay, but a missing saved answer is fetched live (the reader then saves it under the same name)."""
    def call_tool(self, pdf_path, tool, prompt, extra="", max_tokens=0):
        pack, kind = Path(pdf_path).parent.name, loader.KIND[tool["name"]]
        self.n[(pack, kind)] = self.n.get((pack, kind), 0) + 1
        name = f"{pack}_{kind}_attempt{self.n[(pack, kind)]}"
        try:
            return self.load(name, llm_common.stamp(tool, prompt))
        except loader.NeedsLive:                           # missing, or saved with a different prompt or model: read it again
            pass
        return llm_common.call_tool(pdf_path, tool, prompt, extra, max_tokens=max_tokens)


@contextmanager
def hybrid_calls(rp):
    """Readers' model call -> saved answer if there is one, else live. Their own saving stays ON."""
    changed = []
    for m in (loader.common, loader.accounts_pdf, loader.credit_pdf, loader.bank_pdf, loader.application_form):
        if hasattr(m, "call_tool"):
            changed.append((m, m.call_tool)); m.call_tool = rp.call_tool
    try:
        yield
    finally:
        for m, old in changed:
            m.call_tool = old


class CapExceeded(Exception):
    pass


class Meter:
    def __init__(self, cap):
        self.cap, self.calls, self.tokens_in, self.tokens_out, self.hit_cap = cap, 0, 0, 0, False


@contextmanager
def metered(cap):
    """Counts every model call (whichever code makes it) and refuses call number cap+1 before it is sent."""
    meter = Meter(cap)
    try:
        import anthropic
    except ImportError:          # no package: nothing can be called, so nothing to count
        yield meter
        return
    real = anthropic.Anthropic

    class Client:
        def __init__(self, *a, **k):
            self._c, self.messages = real(*a, **k), self

        def create(self, **kw):
            if meter.calls >= meter.cap:
                meter.hit_cap = True
                raise CapExceeded(f"the limit of {meter.cap} model calls was reached")
            meter.calls += 1
            msg = self._c.messages.create(**kw)
            u = getattr(msg, "usage", None)
            meter.tokens_in += getattr(u, "input_tokens", 0) or 0
            meter.tokens_out += getattr(u, "output_tokens", 0) or 0
            return msg
    anthropic.Anthropic = Client
    try:
        yield meter
    finally:
        anthropic.Anthropic = real


@contextmanager
def saving_to(out_dir):
    old = llm_common.OUT_DIR
    llm_common.OUT_DIR = Path(out_dir)
    try:
        yield
    finally:
        llm_common.OUT_DIR = old


def extract_live(pid: str, data, out_dir, progress=None):
    """Intake, readers, bank tagging: each calls the model only for answers not saved yet."""
    tick = progress or (lambda stage, state: None)
    data, out = Path(data), Path(out_dir)
    out.mkdir(exist_ok=True)
    files = sorted(f for f in (data / "packs" / pid).iterdir() if f.is_file())
    ip = out / f"{pid}_intake.json"
    tick("intake", "start")
    if not ip.exists() or intake_stale(ip):
        results = [intake.classify_file(f, pid) for f in files]
        json.dump({"pack": pid, "files": results, "pack_level": intake.pack_level(results), "stamp": intake_stamp()}, open(ip, "w"), indent=1, default=str)
    found = json.load(open(ip))["pack_level"]["found"]
    tick("intake", "done")
    rp = HybridRp(out)
    with hybrid_calls(rp):
        tick("read", "start")
        results, _ = loader.read_documents(data, pid, found, rp)
        tick("read", "done")
        bank = results.get("bank_statements", {})
        if bank.get("status") != "ok":
            tick("tag", "skipped")
        else:
            tick("tag", "start")
            st = bank["statement"]
            try:
                loader.tag_bank(pid, st, rp)                         # all tag answers saved? then nothing to do
            except loader.NeedsLive:                                 # (loader's own class: model_steps has a different one)
                descs = sorted({t.description for t in st.txns if bank_tags.taggable(t.model_dump())})
                bank_tags.tag_descriptions(descs, pack=pid)          # live; saves its answers (a partial earlier set is replaced)
            tick("tag", "done")


# ------------------------------------------------------------------ the whole step
def ingest(files, data="uploads", out_dir="outputs", live=False, confirm_synthetic=False, cap=DEFAULT_CAP, no_cache=False, pol=None, progress=None) -> dict:
    """progress(stage, state) is optional: the page uses it to show each stage as it starts and finishes. It never changes a result."""
    data = Path(data)
    probs = validate_upload(files)
    if probs:
        return {"status": "rejected", "problems": probs}
    pid = pack_id_for(files)
    stage_pack(files, pid, data)
    if no_cache:
        clear_pack(pid, out_dir)
    pol = pol or load_policy()
    base = {"pack": pid, "cap": cap, "plan": plan_calls(pid, data, out_dir, pol)}
    if not live:
        return {**base, "status": "dry_run"}
    if not confirm_synthetic:
        return {**base, "status": "not_confirmed", "problems": ["confirm that the files are synthetic or public data"]}
    if base["plan"]["total"] > cap:
        return {**base, "status": "over_cap"}
    with metered(cap) as meter, saving_to(out_dir):
        try:
            extract_live(pid, data, out_dir, progress)
            r = run_packs.run_one(data, pid, pol, out_dir, Steps(out_dir, live=True), progress=progress)
            status = r["status"]
        except CapExceeded as e:
            r, status = {"error": str(e)}, "stopped_at_cap"
        except Exception as e:                                   # never turned into a decision
            r, status = {"error": f"{type(e).__name__}: {str(e)[:300]}"}, "error"
    used = {"calls": meter.calls, "tokens_in": meter.tokens_in, "tokens_out": meter.tokens_out, "cap_reached": meter.hit_cap}
    up = Path(out_dir) / "uploads"; up.mkdir(parents=True, exist_ok=True)
    json.dump({"pack": pid, "files": {safe_name(Path(f).name): hashlib.sha256(Path(f).read_bytes()).hexdigest()[:16] for f in files},
               "status": status, **used, "cap": cap, "time": datetime.now(timezone.utc).isoformat(timespec="seconds")},
              open(up / f"{pid}.json", "w"), indent=1)
    res_obj = r.get("result") if isinstance(r, dict) else None
    log_run(out_dir, "upload", pid, status, res_obj, used, note=None if status == "ok" else str(r.get("error") or r.get("needs_live") or "")[:300])
    return {**base, "status": status, "run": r, **used}


def report(r: dict):
    if r["status"] == "rejected":
        print("Upload rejected:", *r["problems"], sep="\n  "); return
    p = r["plan"]
    print(f"pack {r['pack']}: {'exactly' if p['exact'] else 'about'} {p['total']} model call(s) needed "
          f"(intake {p['intake']}, readers {p['readers']}, tagging {p['tagging']}, sector {p['sector']}, review {p['review']}, second reads {p['second_reads']}); cap {r['cap']}")
    for n in p["notes"]: print("  note:", n)
    s = r["status"]
    if s == "dry_run": print("DRY RUN: nothing was sent."); return
    if s == "not_confirmed": print("NOT RUN:", *r["problems"]); return
    if s == "over_cap": print("NOT RUN: the plan is over the cap, nothing was sent."); return
    print(f"live model calls: {r['calls']}; tokens in {r['tokens_in']}, out {r['tokens_out']}" + ("; CAP REACHED" if r["cap_reached"] else ""))
    if s in ("stopped_at_cap", "error"):
        print(f"NOT TRIAGED ({s}): {r['run']['error']}. No decision was made: send this pack to a human."); return
    if s != "ok":
        print(f"NOT TRIAGED ({s}): {r['run'].get('needs_live') or r['run'].get('error')}. No decision was made: send this pack to a human."); return
    res = r["run"]["result"]
    print(f"OUTCOME: {res.outcome} -> {res.routed_to} (confidence {res.confidence}). Policy {res.policy_version}. A human makes the final decision.")
    if res.outcome == "Auto-decline": print("  draft decline (not sent):", *res.drafts.decline_sentences)
    if res.outcome == "Request more info": print("  draft request (not sent):", *res.drafts.request_list)
    for x in res.not_assessed: print("  not assessed:", x)
    print("  summary:", res.summary.text)
    for fl in res.red_flags: print(f"  red flag [{fl.source}]: {fl.text}")


if __name__ == "__main__":
    a = sys.argv[1:]
    cap = DEFAULT_CAP
    if "--cap" in a:
        i = a.index("--cap"); cap = int(a[i + 1]); a = a[:i] + a[i + 2:]
    args = [x for x in a if not x.startswith("--")]
    if not args:
        sys.exit("give the folder that holds the pack's files")
    folder = Path(args[0])
    if not folder.is_dir():
        sys.exit(f"{folder} is not a folder")
    r = ingest(sorted(p for p in folder.iterdir() if p.is_file()), live="--live" in a,
               confirm_synthetic="--confirm-synthetic" in a, cap=cap, no_cache="--no-cache" in a)
    report(r)