"""Tests for the audit log (offline, no model). """
import sys, tempfile
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))
import audit_log as al
from models import PackResult
from make_mock_results import make

n = 0
def check(msg, got, want):
    global n
    assert got == want, f"{msg}: got {got!r}, wanted {want!r}"
    n += 1

with tempfile.TemporaryDirectory() as t:
    out = Path(t)
    res = PackResult(**make("T1", "Refer: standard review").model_dump())
    check("empty log reads as empty", al.read_log(out), [])
    a = al.log_run(out, "upload", "T1", "ok", res, {"calls": 9, "tokens_in": 100, "tokens_out": 20})
    b = al.log_run(out, "upload", "T1", "ok", res, {"calls": 0, "tokens_in": 0, "tokens_out": 0})       # the same pack run again
    rows = al.read_log(out)
    check("both runs of the same pack are kept", len(rows), 2)
    check("each run has its own saved result", (a["result_file"] != b["result_file"], (out / a["result_file"]).exists(), (out / b["result_file"]).exists()), (True, True, True))
    check("the line carries company, amount, outcome and policy", (rows[0]["company_name"], rows[0]["amount_requested"], rows[0]["outcome"], rows[0]["policy_version"]),
          ("Harbour Lane Kitchens Ltd", "\u00a340,000", "Refer: standard review", res.policy_version))
    check("calls and tokens recorded", (rows[0]["model_calls"], rows[0]["tokens_in"], rows[0]["tokens_out"]), (9, 100, 20))
    c = al.log_run(out, "test pack replay", "ST05", "needs_live", None, note="model step not saved")
    check("a run with no decision is logged with no outcome", (c["outcome"], c["status"], c["result_file"], c["note"]), (None, "needs_live", None, "model step not saved"))
    check("three lines in all", len(al.read_log(out)), 3)
    with open(out / al.LOG, "a", encoding="utf-8") as fh: fh.write("{damaged\n")
    al.log_run(out, "upload", "T2", "ok", res)
    check("a damaged line does not hide the others", len(al.read_log(out)), 4)
    first = (out / al.LOG).read_text(encoding="utf-8").splitlines()[0]
    al.log_run(out, "upload", "T3", "ok", res)
    check("earlier lines are never changed", (out / al.LOG).read_text(encoding="utf-8").splitlines()[0], first)
    try:
        al.log_run(out, "somewhere else", "T9", "ok"); bad = False
    except AssertionError:
        bad = True
    check("an unknown source is refused", bad, True)

print(f"audit log tests: {n} passed, 0 failed (offline)")