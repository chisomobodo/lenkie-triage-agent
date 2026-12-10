
import json, sys, tempfile, types
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import ingest_pack as ip
import loader, llm_common, bank_tags
from policy import load_policy

DATA, pol = Path("data"), load_policy()
passed = failed = 0


def check(name, got, want):
    global passed, failed
    if got == want:
        passed += 1
    else:
        failed += 1
        print(f"FAIL: {name}: got {got!r}, wanted {want!r}")


# ---- fake 'anthropic' package: counts calls, answers with no tool call (so every document looks unreadable), or raises
class Fake:
    calls, fail = 0, False


class FakeClient:
    def __init__(self, *a, **k):
        self.messages = self

    def create(self, **kw):
        Fake.calls += 1
        if Fake.fail:
            raise RuntimeError("boom")
        return types.SimpleNamespace(content=[], usage=types.SimpleNamespace(input_tokens=10, output_tokens=5), stop_reason="end_turn")


fake_mod = types.ModuleType("anthropic"); fake_mod.Anthropic = FakeClient
sys.modules["anthropic"] = fake_mod

# mock saved answers for ST01 (the fixture function lives in test_loader.py above its test code)
src = open(HERE / "test_loader.py").read().split("\nwith tempfile.TemporaryDirectory()")[0]
ns = {"__file__": str(HERE / "test_loader.py")}
exec(compile(src, "test_loader_fixture", "exec"), ns)
mock_outputs = ns["mock_outputs"]
ST01 = sorted((DATA / "packs" / "ST01").iterdir())

with tempfile.TemporaryDirectory() as tmp:
    tmp = Path(tmp)
    up = tmp / "upload"; up.mkdir()

    # --- 1. validating an upload
    def mk(name, data=b"x"):
        (up / name).write_bytes(data); return up / name
    check("no files", ip.validate_upload([]), ["no files were uploaded"])
    check("exe rejected", ip.validate_upload([mk("a.exe")]), ["a.exe: file type not accepted (only PDF, CSV and JSON)"])
    check("empty file rejected", ip.validate_upload([mk("e.pdf", b"")]), ["e.pdf: the file is empty"])
    check("too large rejected", ip.validate_upload([mk("big.pdf", b"x" * 2048)], max_mb=0.001), ["big.pdf: too large (the limit is 0.001 MB)"])
    check("too many files", len(ip.validate_upload([mk(f"f{i}.pdf") for i in range(3)], max_files=2)), 1)
    check("good upload", ip.validate_upload([mk("ok.pdf"), mk("ok.csv"), mk("ok.json")]), [])
    check("path tricks removed", (ip.safe_name("../../etc/passwd.pdf"), ip.safe_name("C:\\x\\y z.csv"), ip.safe_name("a<b>.json")), ("passwd.pdf", "y z.csv", "a_b_.json"))
    check("rejected upload is not staged", ip.ingest([mk("a.exe")], data=tmp / "d0", out_dir=tmp / "o0")["status"], "rejected")
    check("rejected upload leaves no folder", (tmp / "d0").exists(), False)

    # --- 2. pack name from content
    a, b = ip.pack_id_for(ST01), ip.pack_id_for(list(reversed(ST01)))
    check("same files, any order, same id", a, b)
    check("id looks like UP_ + 8 characters", (a.startswith("UP_"), len(a)), (True, 11))
    alt = tmp / "alt"; alt.mkdir()
    for f in ST01: (alt / f.name).write_bytes(f.read_bytes())
    check("same content in another folder, same id", ip.pack_id_for(sorted(alt.iterdir())), a)
    (alt / "bank_statements.csv").write_bytes((alt / "bank_statements.csv").read_bytes() + b"\n")
    check("one changed byte, new id", ip.pack_id_for(sorted(alt.iterdir())) != a, True)

    # --- 3. dry run: free, exact numbers on a fresh pack
    data1, out1 = tmp / "data1", tmp / "out1"
    Fake.calls = 0
    r = ip.ingest(ST01, data=data1, out_dir=out1)
    check("dry run status", r["status"], "dry_run")
    p = r["plan"]
    descs = {t.description for t in loader.bank_extract.parse_csv(DATA / "packs" / "ST01" / "bank_statements.csv").txns if bank_tags.taggable(t.model_dump())}
    check("plan: intake = one call per file", p["intake"], 5)
    check("plan: readers = the three PDFs (JSON form and CSV need no model)", p["readers"], 3)
    check("plan: tagging = chunks of distinct lines", p["tagging"], -(-len(descs) // bank_tags.CHUNK))
    check("plan: total adds up", p["total"], 5 + 3 + p["tagging"] + 3)
    check("dry run makes no model call and writes no answers", (Fake.calls, (out1.exists() and any(out1.iterdir()))), (0, False))
    check("dry run stages the pack under its hash name", sorted(x.name for x in (data1 / "packs" / r["pack"]).iterdir()), sorted(f.name for f in ST01))

    # --- 4. refusals before any call
    Fake.calls = 0
    check("live without the synthetic tick", ip.ingest(ST01, data=data1, out_dir=out1, live=True)["status"], "not_confirmed")
    check("plan over the cap is refused", ip.ingest(ST01, data=data1, out_dir=out1, live=True, confirm_synthetic=True, cap=3)["status"], "over_cap")
    check("no model call in either case", Fake.calls, 0)

    # --- 5. cache: an upload whose answers are all saved needs no model call and gives a result
    data2, out2 = tmp / "data2", tmp / "out2"; out2.mkdir()
    mock_outputs(out2)
    pid = ip.pack_id_for(ST01)
    for f in list(out2.glob("ST01_*.json")):
        f.rename(out2 / f.name.replace("ST01_", pid + "_", 1))
    Fake.calls = 0
    r = ip.ingest(ST01, data=data2, out_dir=out2, live=True, confirm_synthetic=True)
    check("cached: nothing left to call", (r["plan"]["total"], r["plan"]["exact"]), (0, True))
    check("cached: status ok, no model call", (r["status"], r["calls"], Fake.calls), ("ok", 0, 0))
    res = r["run"]["result"]
    check("cached: same outcome as the ST01 replay", (res.pack_id, res.outcome, res.audit["mode"]), (pid, "Refer: standard review", "live"))
    check("cached: amount requested", res.amount_requested, "£40,000")
    check("cached: company name and number come from the documents", (res.company_name, res.company_number), ("Harbour Lane Kitchens Ltd", "SY100001"))
    # progress reports: every stage starts and finishes, in pipeline order, and the result is the same with a callback
    import shutil
    out2b = tmp / "out2b"; shutil.copytree(out2, out2b)        # a copy, so this extra run adds no row to the audit log checked below
    seen = []
    r2 = ip.ingest(ST01, data=data2, out_dir=out2b, live=True, confirm_synthetic=True, progress=lambda st, state: seen.append((st, state)))
    order = [st for st, state in seen if state == "start"]
    check("progress: stages start in pipeline order", order[:3] + order[-5:], ["intake", "read", "tag", "sector", "rules", "second", "route", "summary"])
    check("progress: every started stage finished or was skipped", all(((st, "done") in seen or (st, "skipped") in seen) for st in order), True)
    check("progress: same outcome with a callback", r2["run"]["result"].outcome, res.outcome)
    check("cached: result and upload record written", ((out2 / "results" / f"{pid}.json").exists(), (out2 / "uploads" / f"{pid}.json").exists()), (True, True))

    import audit_log
    lg = audit_log.read_log(out2)
    check("audit log: the upload run is logged with company, amount and outcome", [(x["source"], x["pack_id"], x["company_name"], x["amount_requested"], x["outcome"]) for x in lg],
          [("upload", pid, "Harbour Lane Kitchens Ltd", "£40,000", "Refer: standard review")])
    check("audit log: a copy of the full result is kept", (out2 / lg[0]["result_file"]).exists(), True)

    rb = (out2 / "results" / f"{pid}.json").read_bytes()
    check("result file is UTF-8 (pound sign is C2 A3, not the Windows A3)", (b"\xc2\xa3" in rb, rb.decode("utf-8") != ""), (True, True))
    import models
    (tmp / "old.json").write_bytes('{"v": "\u00a3558,000"}'.replace("\u00a3", "\xa3").encode("cp1252"))     # an OLD result file (Windows encoding)
    (tmp / "new.json").write_bytes('{"v": "\xa3558,000"}'.encode("utf-8"))
    check("tolerant reader: old cp1252 file and new UTF-8 file both read", (models.read_json(tmp / "old.json"), models.read_json(tmp / "new.json")), ({"v": "£558,000"}, {"v": "£558,000"}))

    # --- 6. --no-cache forgets the saved answers (then the plan is the fresh-pack plan again)
    r = ip.ingest(ST01, data=data2, out_dir=out2, no_cache=True)
    check("no-cache: plan is the fresh one", (r["status"], r["plan"]["intake"], r["plan"]["readers"]), ("dry_run", 5, 3))
    check("no-cache: saved files removed", list(out2.glob(f"{pid}_*")), [])

    # --- 7. the fake model answers nothing: every document looks unreadable -> Request more info, never a decline
    Fake.calls = 0
    r = ip.ingest(ST01, data=data2, out_dir=out2, live=True, confirm_synthetic=True)
    check("unreadable everywhere: ran to a result", r["status"], "ok")
    check("unreadable everywhere: Request more info, not a decline", r["run"]["result"].outcome, "Request more info")
    check("unreadable everywhere: calls counted and within the cap", (r["calls"] == Fake.calls, 0 < r["calls"] <= 40, r["cap_reached"]), (True, True, False))
    check("tokens counted from the fake usage", (r["tokens_in"], r["tokens_out"]), (10 * r["calls"], 5 * r["calls"]))

    # --- 7b. readers' answers saved but NO tag answers: tagging must go live, not stop with an error (bug found on the first live run)
    ip.clear_pack(pid, out2); mock_outputs(out2)
    for f in list(out2.glob("ST01_*.json")):
        f.rename(out2 / f.name.replace("ST01_", pid + "_", 1))
    for f in out2.glob(f"{pid}_tags_*"): f.unlink()
    Fake.calls = 0
    r = ip.ingest(ST01, data=data2, out_dir=out2, live=True, confirm_synthetic=True)
    check("missing tag answers: tagging runs live, no error", (r["status"], 1 <= r["calls"] == Fake.calls), ("ok", True))
    check("missing tag answers: the tag attempts were saved", (out2 / f"{pid}_tags_0_attempt1.json").exists(), True)

    # --- 8. the cap stops a run in progress, and nothing is decided
    ip.clear_pack(pid, out2)
    real_plan = ip.plan_calls
    ip.plan_calls = lambda *a, **k: {"total": 1, "exact": False, "notes": [], "intake": 1, "readers": 0, "tagging": 0, "sector": 0, "review": 0, "second_reads": 0}
    Fake.calls = 0
    r = ip.ingest(ST01, data=data2, out_dir=out2, live=True, confirm_synthetic=True, cap=3)
    ip.plan_calls = real_plan
    check("cap reached mid-run", (r["status"], r["calls"], Fake.calls, r["cap_reached"]), ("stopped_at_cap", 3, 3, True))
    check("cap reached: no result file", (out2 / "results" / f"{pid}.json").exists(), False)

    # --- 9. an API error is reported as an error, never as a decision
    ip.clear_pack(pid, out2); Fake.fail, Fake.calls = True, 0
    r = ip.ingest(ST01, data=data2, out_dir=out2, live=True, confirm_synthetic=True)
    Fake.fail = False
    check("api error -> error status, no result file", (r["status"], "boom" in r["run"]["error"], (out2 / "results" / f"{pid}.json").exists()), ("error", True, False))

    # --- 10. the call counter works on its own and restores the real client
    Fake.calls = 0
    with ip.metered(2) as m:
        c = sys.modules["anthropic"].Anthropic()
        c.messages.create(); c.messages.create()
        try:
            c.messages.create(); got = "no error"
        except ip.CapExceeded:
            got = "refused"
    check("third call refused, two counted", (got, m.calls, Fake.calls, m.hit_cap, (m.tokens_in, m.tokens_out)), ("refused", 2, 2, True, (20, 10)))
    check("real client restored", sys.modules["anthropic"].Anthropic is FakeClient, True)

    # --- 11. hybrid reader call: saved answer if present, else live
    out3 = tmp / "out3"; out3.mkdir()
    json.dump({"raw": {"saved": True}, "usage": {"input_tokens": 1}}, open(out3 / "UPX_accounts_attempt1.json", "w"))
    seen = []
    old = llm_common.call_tool
    llm_common.call_tool = lambda *a, **k: (seen.append(a[1]["name"]) or ({"live": True}, {}))
    try:
        rp = ip.HybridRp(out3)
        tool = {"name": "submit_accounts"}
        r1 = rp.call_tool(Path("data/packs/UPX/accounts.pdf"), tool, "p")
        r2 = rp.call_tool(Path("data/packs/UPX/accounts.pdf"), tool, "p")
    finally:
        llm_common.call_tool = old
    check("hybrid: attempt 1 from the saved file, attempt 2 live", (r1[0], r2[0], seen), ({"saved": True}, {"live": True}, ["submit_accounts"]))

    # --- 12. stamps (decision 43): a saved answer made with a different prompt or model is read again; legacy (unstamped) answers are accepted
    out4 = tmp / "out4"; out4.mkdir()
    tool = {"name": "submit_accounts"}
    good = llm_common.stamp(tool, "p")
    def put(name, usage): json.dump({"raw": {"saved": name}, "usage": usage}, open(out4 / f"{name}.json", "w"))
    put("UPX_accounts_attempt1", {"input_tokens": 1, **good})                         # same prompt and model -> reused
    put("UPX_accounts_attempt2", {"input_tokens": 1, "model": "other-model", "prompt_hash": good["prompt_hash"]})   # different model -> stale
    put("UPX_accounts_attempt3", {"input_tokens": 1, "model": good["model"], "prompt_hash": "000000000000"})        # different prompt -> stale
    put("UPX_accounts_attempt4", {"input_tokens": 1})                                  # legacy, no stamp -> accepted
    seen = []
    llm_common.call_tool = lambda *a, **k: (seen.append("live") or ({"live": True}, {}))
    try:
        rp = ip.HybridRp(out4)
        got = [rp.call_tool(Path("data/packs/UPX/accounts.pdf"), tool, "p")[0] for _ in range(4)]
    finally:
        llm_common.call_tool = old
    check("stamps: same reused, other model and other prompt read again, legacy reused", (got, len(seen)),
          ([{"saved": "UPX_accounts_attempt1"}, {"live": True}, {"live": True}, {"saved": "UPX_accounts_attempt4"}], 2))
    check("stamps: the retry wording is not part of the fingerprint", llm_common.stamp(tool, "p") == llm_common.stamp(tool, "p"), True)
    check("stamps: a changed prompt changes the fingerprint", llm_common.stamp(tool, "p") != llm_common.stamp(tool, "p2"), True)
    # saved intake sorting: stamped and current -> kept; stamped with another prompt -> redone; unstamped -> kept
    for nm, st, want in (("a", ip.intake_stamp(), False), ("b", {"model": "x", "prompt_hash": "0"}, True), ("c", None, False)):
        pth = out4 / f"UPY_{nm}_intake.json"; json.dump({"pack_level": {}, **({"stamp": st} if st else {})}, open(pth, "w"))
        check(f"intake stamp {nm}: stale={want}", ip.intake_stale(pth), want)

# --- 13. a form with no business description: the sector check makes no model call, so the plan must not count it
import types
from facts import SectorFact
_old = (ip.loader.load_pack, ip.run_sector, ip.call_names, ip.evaluate)
try:
    _facts = types.SimpleNamespace(business_description=types.SimpleNamespace(value=None, ev=None), sic_description=types.SimpleNamespace(value=None, ev=None), sector=None)
    ip.loader.load_pack = lambda *a, **k: types.SimpleNamespace(needs_live=[], facts=_facts)
    ip.run_sector = lambda *a, **k: (SectorFact(status="unclear"), {})
    ip.call_names = lambda *a, **k: []
    ip.evaluate = lambda *a, **k: {"hard": []}
    with tempfile.TemporaryDirectory() as _t:
        _o = Path(_t); json.dump({"raw": {}, "usage": {}}, open(_o / "UP_zz_review_1.json", "w"))
        _p = ip.plan_calls("UP_zz", Path(_t), _o, pol)
        check("no description: plan counts no sector calls", (_p["sector"], _p["review"], _p["total"], _p["exact"]), (0, 0, 0, True))
        _facts.business_description.value = "A bakery"
        _p = ip.plan_calls("UP_zz", Path(_t), _o, pol)
        check("with a description: plan counts both sector reads", (_p["sector"], _p["total"]), (2, 2))
        _facts.business_description.value = None; _facts.sic_description.value = "Site preparation"
        _p = ip.plan_calls("UP_zz", Path(_t), _o, pol)
        check("no form description but a Companies House SIC description: plan counts both sector reads", (_p["sector"], _p["total"]), (2, 2))
finally:
    ip.loader.load_pack, ip.run_sector, ip.call_names, ip.evaluate = _old

print(f"ingest tests: {passed} passed, {failed} failed (offline; fake model; the live path has not been run on the API)")
sys.exit(1 if failed else 0)