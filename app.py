
import csv, os, sys, tempfile
from pathlib import Path

import streamlit as st

HERE = Path(__file__).resolve().parent
os.chdir(HERE)                                   # the pipeline reads config/policy.json relative to this folder
sys.path.insert(0, str(HERE / "triage"))
import ui_parts as ui                            # noqa: E402
from audit_log import read_log                   # noqa: E402
from models import read_json                     # noqa: E402
from policy import load_policy                   # noqa: E402

DATA = os.environ.get("LENKIE_DATA", "uploads")
OUT = os.environ.get("LENKIE_OUT", "outputs")
KEY = os.environ.get("LENKIE_KEY", "data")
CAP = int(os.environ.get("LENKIE_CAP", "40"))
EXPECT = {"Standard": "Refer: standard review", "Decline": "Auto-decline", "Senior": "Refer: senior review", "Request info": "Request more info"}

st.set_page_config(page_title="Lenkie triage prototype", page_icon="●", layout="centered")
st.markdown(ui.style_tag(), unsafe_allow_html=True)


@st.cache_resource
def policy():
    return load_policy(Path("config/policy.json"))


def labels() -> dict:
    return {k: v.label for k, v in policy().rule_info.items()}


def routed_to() -> dict:
    return dict(policy().routing.routed_to)


def show_result(res: dict, usage=None):
    """One result: the route diagram first, then the verdict, then the detail tabs."""
    st.markdown(ui.route_diagram(res["outcome"], res["pack_id"], routed_to(), res.get("company_name")), unsafe_allow_html=True)
    st.markdown(ui.verdict(res, routed_to(), usage), unsafe_allow_html=True)
    t = st.tabs(["Rules checked", "Key figures", "Red flags", "Draft message", "Audit trail"])
    with t[0]:
        st.markdown(ui.rules_html(res, labels()), unsafe_allow_html=True)
    with t[1]:
        st.markdown(ui.figures_html(res), unsafe_allow_html=True)
    with t[2]:
        st.markdown(ui.flags_html(res), unsafe_allow_html=True)
    with t[3]:
        st.markdown(ui.draft_html(res), unsafe_allow_html=True)
    with t[4]:
        st.markdown(ui.audit_html(res, usage), unsafe_allow_html=True)


# ------------------------------------------------------------------ mode 1: upload
def upload_mode():
    from ingest_pack import ingest, validate_upload   # noqa: E402
    st.markdown(ui.stepper(), unsafe_allow_html=True)
    files = st.file_uploader("Drop the application documents here", type=["pdf", "csv", "json"], accept_multiple_files=True,
                             help="Application form, Companies House record, accounts, bank statements and credit report. Synthetic or public data only.")
    if not files:
        st.markdown(ui.problem_card("Nothing added yet", ["Add the files for one application. The next step shows how many model calls the pack needs, before anything is sent."]), unsafe_allow_html=True)
        return
    work = Path(st.session_state.setdefault("tmp", tempfile.mkdtemp(prefix="lenkie_up_")))
    paths = []
    for f in files:
        p = work / f.name
        p.write_bytes(f.getvalue())
        paths.append(p)
    probs = validate_upload(paths)
    if probs:
        st.markdown(ui.problem_card("These files cannot be used", probs), unsafe_allow_html=True)
        return
    plan = ingest(paths, data=DATA, out_dir=OUT, live=False, cap=CAP)          # free: counts calls only
    pid = plan["pack"]
    st.markdown('<h2 class="sec">Check the plan</h2>', unsafe_allow_html=True)
    st.markdown(ui.plan_card(plan["plan"], CAP, pid), unsafe_allow_html=True)
    over = plan["plan"]["total"] > CAP
    if over:
        st.markdown(ui.problem_card("Over the limit", [f"This pack needs more than {CAP} model calls, so it will not run."]), unsafe_allow_html=True)
    ok = st.checkbox("These files are synthetic or public data. No real personal data.", key=f"syn_{pid}")
    if st.button("Confirm and run", type="primary", disabled=over or not ok, key=f"run_{pid}"):
        if not os.environ.get("ANTHROPIC_API_KEY") and plan["plan"]["total"] > 0:
            st.markdown(ui.problem_card("No API key found", ["Set ANTHROPIC_API_KEY in the terminal that started this page, then restart it. Nothing was sent."]), unsafe_allow_html=True)
        else:
            slot = st.empty()
            states = {k: "pending" for k, _ in ui.STAGES}
            slot.markdown(ui.progress_card(states), unsafe_allow_html=True)

            def on_stage(stage, state):                       # called by the pipeline as each stage starts and finishes
                states[stage] = {"start": "running", "done": "done", "skipped": "skipped"}[state]
                slot.markdown(ui.progress_card(states), unsafe_allow_html=True)

            r = ingest(paths, data=DATA, out_dir=OUT, live=True, confirm_synthetic=True, cap=CAP, progress=on_stage)
            if r["status"] != "ok":                            # whatever was running when it stopped is shown as stopped
                states = {k: ("failed" if v == "running" else v) for k, v in states.items()}
            slot.empty()
            st.session_state[f"res_{pid}"] = r
            st.session_state[f"stages_{pid}"] = states
    r = st.session_state.get(f"res_{pid}")
    if not r:
        return
    if st.session_state.get(f"stages_{pid}"):
        st.markdown('<h2 class="sec">What the agent did</h2>', unsafe_allow_html=True)
        st.markdown(ui.progress_card(st.session_state[f"stages_{pid}"], finished=True), unsafe_allow_html=True)
    st.markdown('<h2 class="sec">Result</h2>', unsafe_allow_html=True)
    usage = {"calls": r.get("calls"), "tokens_in": r.get("tokens_in", 0), "tokens_out": r.get("tokens_out", 0)}
    s = r["status"]
    if s == "ok":
        show_result(r["run"]["result"].model_dump(), usage)
    else:
        why = r.get("run", {}).get("error") or r.get("run", {}).get("needs_live") or "; ".join(r.get("problems", [])) or s
        lines = [f"Status: {s}. {why}", "No decision was made. Send this pack to a human reviewer."]
        if usage["calls"] is not None:
            lines.append(f"Model calls: {usage['calls']}. Tokens in {usage['tokens_in']:,}, out {usage['tokens_out']:,}.")
        st.markdown(ui.problem_card("Not triaged", lines), unsafe_allow_html=True)


# ------------------------------------------------------------------ mode 2: browse the test packs
def browse_mode():
    key_path = Path(KEY) / "packs_master.csv"
    if not key_path.exists():
        st.markdown(ui.problem_card("Test packs not found", [f"Expected {key_path}. Start Streamlit from the lenkie_agent folder."]), unsafe_allow_html=True)
        return
    key = list(csv.DictReader(open(key_path, encoding="utf-8-sig")))
    rows = []
    for k in key:
        p = Path(OUT) / "results" / f"{k['pack_id']}.json"
        r = read_json(p) if p.exists() else None
        rows.append(dict(pack_id=k["pack_id"], description=k["description"], expected_outcome=EXPECT.get(k["expected_outcome"]),
                         agent_outcome=r["outcome"] if r else None, confidence=(r or {}).get("confidence"), routed_to=(r or {}).get("routed_to"),
                         summary=((r or {}).get("summary") or {}).get("text"), soft_flags=(r or {}).get("soft_flags"), good=k["good_application"]))
    have = [x for x in rows if x["agent_outcome"]]
    match = [x for x in have if x["agent_outcome"] == x["expected_outcome"]]
    false_dec = [x for x in have if x["agent_outcome"] == "Auto-decline" and x["expected_outcome"] != "Auto-decline"]
    refer = [x for x in have if x["agent_outcome"].startswith("Refer")]
    pct = lambda a, b: f"{round(100 * a / b)}%" if b else "n/a"
    st.markdown('<h2 class="sec">Test packs against the answer key</h2>', unsafe_allow_html=True)
    st.markdown("<p style='color:var(--slate);max-width:62ch'>The key was written before the agent ran. Same author and generator as the packs, so this is a spot check, not proof.</p>", unsafe_allow_html=True)
    st.markdown(ui.stat_strip([(f"{len(match)} of {len(have)}", "match the key"), (str(len(false_dec)), "false declines"),
                               (pct(len(refer), len(have)), "referred to a person"), (str(len(have)), "packs with a saved result")]), unsafe_allow_html=True)
    tabs = st.tabs([f"{o} ({sum(1 for x in have if x['agent_outcome'] == o)})" for o in ui.OUTCOMES])
    for tab, o in zip(tabs, ui.OUTCOMES):
        with tab:
            st.markdown(f"<p style='color:var(--slate)'>{ui.E(ui.META[o]['blurb'])}.</p>", unsafe_allow_html=True)
            mine = [x for x in have if x["agent_outcome"] == o]
            st.markdown("".join(ui.pack_row(x) for x in mine) or "<p>No packs here.</p>", unsafe_allow_html=True)


def history_mode():
    rows = read_log(OUT)
    st.markdown('<h2 class="sec">Every application processed</h2>', unsafe_allow_html=True)
    st.markdown("<p style='color:var(--slate);max-width:62ch'>One line is added for every run and never changed, including runs that ended without a decision. "
                "Repeat runs of the same pack each keep their own saved result.</p>", unsafe_allow_html=True)
    with_tests = st.checkbox("Include test-pack runs", value=False)
    shown = [r for r in rows if with_tests or r.get("source") == "upload"]
    st.markdown(ui.log_table(shown), unsafe_allow_html=True)
    openable = [r for r in shown if r.get("result_file")]
    if openable:
        pick = st.selectbox("Open a saved result", openable, format_func=lambda r: f'{r["logged_at"].replace("T", " ")}  {r["pack_id"]}  {r.get("outcome")}', index=None)
        p = Path(OUT) / pick["result_file"] if pick else None
        if p and p.exists():
            show_result(read_json(p))


# ------------------------------------------------------------------ page
st.markdown(ui.hero(), unsafe_allow_html=True)
a, b, c = st.tabs(["Upload a pack", "Browse the test packs", "All processed applications"])
with a:
    upload_mode()
with b:
    browse_mode()
with c:
    history_mode()