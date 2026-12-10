
import sys, tempfile
from pathlib import Path
from types import SimpleNamespace as NS
sys.path.insert(0, str(Path(__file__).resolve().parent))
import run_packs, ui_parts as ui
from make_mock_results import make

n = 0
def check(cond, msg):
    global n
    assert cond, msg
    n += 1

def fake_run(second_read_result, boom_in=None):
    """Run run_one with every step replaced; returns the list of (stage, state) reports and run_one's answer."""
    seen = []
    ld = NS(needs_live=[], facts=NS(sector=None), state=NS(second_read={}), hashes={}, notes=[], usage={})
    res = make("UP_x", "Refer: standard review")
    dec = NS(to_pack_result=lambda pack, pol, summary: res)
    def step(name, value):
        def f(*a, **k):
            if name == boom_in:
                raise RuntimeError("boom")
            return value
        return f
    old = {k: getattr(run_packs, k) for k in ("load_pack", "run_sector", "evaluate", "run_second_reads", "route", "key_figures", "run_review", "company_identity", "requested_amount")}
    run_packs.load_pack = lambda *a, **k: ld
    run_packs.run_sector = step("sector", (NS(status="no"), {}))
    run_packs.evaluate = step("rules", {"hard": []})
    run_packs.run_second_reads = step("second", (second_read_result, {}))
    run_packs.route = step("route", dec)
    run_packs.key_figures = step("route", [])
    run_packs.run_review = step("summary", (None, [], {}))
    run_packs.company_identity = lambda f: {}
    run_packs.requested_amount = lambda f: {}
    try:
        with tempfile.TemporaryDirectory() as d:
            try:
                out = run_packs.run_one(Path(d), "UP_x", None, d, NS(live=False, unverified=[]), progress=lambda s, st: seen.append((s, st)))
            except RuntimeError as e:
                out = str(e)
    finally:
        for k, v in old.items():
            setattr(run_packs, k, v)
    return seen, out

# order of reports when a second read happened
seen, out = fake_run({"ccj": "agree"})
check(out["status"] == "ok", "run still succeeds with a progress callback")
check([s for s, _ in seen] == ["sector", "sector", "rules", "rules", "second", "second", "route", "route", "summary", "summary"], "each stage reports start then done, in order")
check(seen[5] == ("second", "done"), "second read reported done when one happened")
# no second read needed -> skipped
seen, _ = fake_run({})
check(("second", "skipped") in seen and ("second", "done") not in seen, "second read reported not needed")
# a failure stops the reports after the stage that was running
seen, out = fake_run({}, boom_in="rules")
check(seen[-1] == ("rules", "start") and out == "boom", "a failure leaves the running stage without a done report")
# no callback is fine
ld_ok = fake_run({})
check(ld_ok[1]["status"] == "ok", "works with no callback")

# the checklist
keys = [k for k, _ in ui.STAGES]
check(keys == ["intake", "read", "tag", "sector", "rules", "second", "route", "summary"], "stage keys")
h = ui.progress_card({})
check(h.count('class="dot"') == 8 and "Waiting" in h and "0 of 8 stages finished" in h and "Keep this page open" in h, "all waiting at the start")
h = ui.progress_card({"intake": "done", "read": "running", "tag": "skipped"})
check('<li class="done">' in h and '<li class="run">' in h and '<li class="skip">' in h, "done, working and not-needed rows")
check("✓" in h and "Working" in h and "Done" in h and "Not needed" in h, "each state also has a word, not colour alone")
check("2 of 8 stages finished" in h, "skipped counts as finished")
h = ui.progress_card({k: "done" for k in keys}, finished=True)
check("8 of 8 stages finished" in h and "Keep this page open" not in h and "<h3>Progress</h3>" in h, "finished card")
h = ui.progress_card({"intake": "done", "read": "failed"})
check('<li class="fail">' in h and "Stopped" in h, "failed row")
check("<script" not in ui.progress_card({"<b>": "done"}), "unknown state key is harmless")
print(f"progress tests: {n} passed (offline; stand-ins for the steps; not run on the API)")