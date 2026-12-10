
import html
import re

OUTCOMES = ["Auto-decline", "Request more info", "Refer: standard review", "Refer: senior review"]
# colour = the strong colour of the outcome; ink = text colour on top of it; tint = a pale version for chips
META = {
    "Auto-decline": dict(colour="#B23A48", ink="#FFFFFF", tint="#FBECEE", glyph="×", blurb="Lead closed, with a plain-English reason"),
    "Request more info": dict(colour="#F5A623", ink="#101B36", tint="#FFF3DC", glyph="?", blurb="Missing or unreadable documents"),
    "Refer: standard review": dict(colour="#2F6FDE", ink="#FFFFFF", tint="#E7EFFD", glyph="→", blurb="A credit analyst picks it up"),
    "Refer: senior review": dict(colour="#1A2D5B", ink="#FFFFFF", tint="#E4E9F5", glyph="⇉", blurb="Needs a senior pair of eyes"),
}
FIGURE_NAMES = {"revenue": "Revenue", "profit_before_tax": "Profit before tax", "average_bank_balance": "Average bank balance",
                "existing_debt": "Existing debt", "company_age": "Company age", "company_credit_score": "Company credit score",
                "director_credit_scores": "Director credit scores"}
STATUS = {"pass": ("Pass", "ok"), "fail": ("Fail", "bad"), "unknown": ("Not assessed", "na")}
PAGE_CHECK = {"confirmed": "page confirmed", "not_checkable_scan": "scanned page, not checkable", "failed": "page check failed"}

E = lambda x: html.escape("" if x is None else str(x), quote=True)


# ------------------------------------------------------------------ style
CSS = """
@import url('https://fonts.googleapis.com/css2?family=IBM+Plex+Sans:wght@400;500;600&family=Kumbh+Sans:wght@500;700;800&display=swap');
:root{--navy:#1A2D5B;--ink:#101B36;--amber:#F5A623;--mist:#F7FAFF;--haze:#EDF1FA;--line:#DCE3F2;--grey:#778190;--slate:#3B4359;
--brick:#B23A48;--green:#2E7D5B;--lane:76px;--fh:'Kumbh Sans','IBM Plex Sans',system-ui,sans-serif;--fb:'IBM Plex Sans',system-ui,sans-serif}
.stApp{background:linear-gradient(180deg,#E7E9FF 0,#F4F6FF 360px,#FFFFFF 760px);color:var(--ink);font-family:var(--fb)}
[data-testid="stHeader"]{background:transparent}
[data-testid="stToolbar"],[data-testid="stDecoration"],footer,#MainMenu{visibility:hidden;height:0}
.block-container{max-width:1080px;padding:2.2rem 1.25rem 5rem}
.stApp p,.stApp li,.stApp label{font-family:var(--fb)}
.hero{text-align:center;padding:1.6rem 0 1.4rem}
.hero h1{font-family:var(--fh);font-weight:800;color:var(--navy);font-size:clamp(2rem,4.6vw,3.3rem);line-height:1.08;letter-spacing:-.015em;margin:0 auto .9rem;max-width:22ch}
.hero p{font-size:clamp(1rem,1.6vw,1.15rem);color:var(--slate);margin:0 auto;max-width:46ch;line-height:1.55}
.badge{display:inline-block;font-family:var(--fh);font-weight:700;font-size:.82rem;color:var(--navy);background:#fff;border:1px solid var(--line);border-radius:999px;padding:.3rem .8rem;margin-bottom:1rem}
.badge i{display:inline-block;width:.55rem;height:.55rem;border-radius:50%;background:var(--amber);margin-right:.5rem}
h2.sec{font-family:var(--fh);font-weight:800;color:var(--navy);font-size:1.45rem;letter-spacing:-.01em;margin:2rem 0 .8rem}
.stepper{display:grid;grid-template-columns:repeat(3,1fr);gap:12px;margin:.4rem 0 1.2rem;padding:0;list-style:none;counter-reset:s}
.stepper li{counter-increment:s;background:#fff;border:1px solid var(--line);border-radius:12px;padding:.8rem 1rem;color:var(--slate);font-size:.95rem;line-height:1.4}
.stepper li:before{content:counter(s);display:inline-flex;align-items:center;justify-content:center;width:1.6rem;height:1.6rem;border-radius:50%;background:var(--navy);color:#fff;font-family:var(--fh);font-weight:700;font-size:.85rem;margin-right:.6rem}
.stepper b{font-family:var(--fh);color:var(--navy)}
.card{background:#fff;border:1px solid var(--line);border-radius:12px;padding:1.2rem 1.3rem;margin:.8rem 0}
.card h3{font-family:var(--fh);font-weight:700;color:var(--navy);font-size:1.1rem;margin:0 0 .5rem}
.card p{line-height:1.6;color:var(--slate);margin:.3rem 0;max-width:70ch}
.plan{display:grid;grid-template-columns:auto 1fr;gap:1.2rem 2rem;align-items:center}
.plan-num{font-family:var(--fh);font-weight:800;font-size:clamp(3rem,7vw,4.6rem);line-height:1;color:var(--navy);font-variant-numeric:tabular-nums}
.plan-lab{display:block;color:var(--slate);font-size:.95rem;margin-top:.2rem}
.meter{height:10px;background:var(--haze);border-radius:999px;overflow:hidden}
.meter-fill{display:block;height:100%;width:var(--w);background:var(--amber);border-radius:999px;transform-origin:left;animation:grow .9s cubic-bezier(.2,.7,.2,1) both}
.plan-sub{font-size:.88rem;color:var(--grey);margin-top:.5rem}
.chips{display:flex;flex-wrap:wrap;gap:8px;list-style:none;padding:0;margin:.9rem 0 0;grid-column:1/-1}
.chips li{background:var(--mist);border:1px solid var(--line);border-radius:6px;padding:.25rem .65rem;font-size:.88rem;color:var(--slate);font-variant-numeric:tabular-nums}
.chips b{color:var(--navy);font-weight:600}
.route{display:grid;grid-template-columns:minmax(150px,200px) 1fr;gap:1.4rem;align-items:center;margin:1.2rem 0}
.route-src{background:var(--navy);color:#fff;border-radius:12px;padding:1rem 1.1rem}
.route-src b{display:block;font-family:var(--fh);font-size:1.05rem}
.route-src .route-co{display:block;margin-top:.35rem;font-size:.95rem;font-weight:600;overflow-wrap:anywhere}
.route-src small{display:block;opacity:.75;margin-top:.25rem;font-size:.85rem;overflow-wrap:anywhere}
.route-body{display:grid;grid-template-columns:30px 1fr;position:relative}
.route-rail{position:relative}
.route-rail:before{content:"";position:absolute;left:14px;top:32px;bottom:32px;width:2px;background:var(--line)}
.route-dot{position:absolute;left:8px;top:26px;width:14px;height:14px;border-radius:50%;background:var(--oc);box-shadow:0 0 0 5px rgba(26,45,91,.08);transform:translateY(calc(var(--i)*var(--lane)));animation:travel 1s cubic-bezier(.6,0,.2,1) .25s both}
.route-lanes{list-style:none;margin:0;padding:0;display:grid;gap:12px}
.lane{position:relative;height:64px;display:flex;align-items:center;gap:14px;padding:0 1rem;border:1px solid var(--line);border-radius:12px;background:#fff;overflow:hidden;opacity:.55;animation:dim .5s ease 1.2s both}
.lane.chosen{opacity:1;border-color:var(--oc);animation:none}
.lane-fill{position:absolute;inset:0;background:var(--oc);transform-origin:left;transform:scaleX(1);display:none}
.lane.chosen .lane-fill{display:block;animation:fill .7s cubic-bezier(.2,.7,.2,1) 1.2s both}
.lane-glyph,.lane-text{position:relative;color:var(--slate)}
.lane-glyph{font-family:var(--fh);font-weight:800;font-size:1.3rem;width:1.6rem;text-align:center}
.lane-text b{display:block;font-family:var(--fh);font-size:1rem;color:inherit}
.lane-text small{display:block;font-size:.85rem;opacity:.85;line-height:1.3}
.lane.chosen .lane-glyph,.lane.chosen .lane-text{color:var(--ink);animation:ink .5s ease 1.2s both}
@keyframes travel{from{transform:translateY(0)}}
@keyframes fill{from{transform:scaleX(0)}}
@keyframes dim{from{opacity:1}}
@keyframes ink{to{color:var(--oct)}}
@keyframes grow{from{transform:scaleX(0)}}
.verdict{display:flex;flex-wrap:wrap;align-items:center;gap:.7rem 1rem;margin:.4rem 0 .2rem}
.verdict h2{font-family:var(--fh);font-weight:800;color:var(--navy);font-size:clamp(1.5rem,3vw,2rem);margin:0;letter-spacing:-.01em}
.chip{display:inline-block;border-radius:6px;padding:.2rem .6rem;font-size:.85rem;font-weight:600;background:var(--tint,var(--haze));color:var(--ink)}
.company{margin:0 0 .8rem;font-size:1.05rem;color:var(--ink)}
.company b{font-family:var(--fh);font-size:1.2rem;color:var(--navy)}
.logtab{border-collapse:collapse;width:100%;font-size:.88rem}
.logtab th,.logtab td{text-align:left;padding:.4rem .6rem;border-bottom:1px solid #E2E8F4;white-space:nowrap}
.logtab th{color:var(--slate)}
.company.ask{margin-top:-.3rem}
.company.ask b{font-size:1.1rem}
.company.ask b.miss{color:var(--grey);font-weight:700}
.company .conum{display:inline;color:var(--slate)}
.company span{display:block}
.company .cosrc{font-size:.8rem;color:var(--grey);margin-top:.15rem}
.company .cosrc q{quotes:none}
.company .conote{font-size:.88rem;font-weight:600;color:#8E2A37;margin-top:.25rem}
.human{color:var(--slate);font-size:.95rem;margin:.2rem 0 .6rem}
.summary{font-size:1.08rem;line-height:1.65;color:var(--ink);max-width:68ch;margin:0}
.why{color:var(--slate);font-size:.95rem;margin:.9rem 0 0;max-width:68ch}
.usage{display:flex;flex-wrap:wrap;gap:8px 18px;color:var(--grey);font-size:.88rem;margin:.6rem 0 0;font-variant-numeric:tabular-nums}
.rule{display:grid;grid-template-columns:128px 1fr minmax(150px,230px);gap:.4rem 1.1rem;padding:.85rem 0;border-top:1px solid var(--line);align-items:start}
.rule:first-of-type{border-top:0}
.rule b{font-family:var(--fh);color:var(--navy)}
.rule .val{font-variant-numeric:tabular-nums;color:var(--ink)}
.rule .thr{display:block;color:var(--grey);font-size:.85rem}
.rule .note{display:block;color:var(--slate);font-size:.9rem;margin-top:.15rem}
.ev{grid-column:2/-1;font-size:.85rem;color:var(--grey);line-height:1.45}
.ev q{color:var(--slate);quotes:"\\201c" "\\201d";overflow-wrap:anywhere}
.pill{display:inline-block;border-radius:6px;padding:.2rem .6rem;font-size:.85rem;font-weight:600;text-align:center}
.pill.ok{background:#E3F3EA;color:#1D5B40}.pill.bad{background:#FBECEE;color:#8E2A37}.pill.na{background:#EEF0F5;color:var(--slate)}
.figs{display:grid;grid-template-columns:repeat(auto-fit,minmax(210px,1fr));gap:12px}
.fig{background:var(--mist);border:1px solid var(--line);border-radius:12px;padding:.9rem 1rem}
.fig span{display:block;color:var(--slate);font-size:.9rem}
.fig b{display:block;font-family:var(--fh);font-weight:800;font-size:1.55rem;color:var(--navy);margin:.15rem 0;font-variant-numeric:tabular-nums;overflow-wrap:anywhere}
.fig b.miss{font-size:1rem;color:var(--grey);font-weight:700}
.evl{margin-top:.55rem;font-size:.82rem;line-height:1.45;color:var(--grey);overflow-wrap:anywhere}
.evl span{display:block}
.evl .evtxt{color:var(--slate);margin-top:.1rem}
.fig .evl b{font-weight:600;color:var(--ink);font-size:inherit;font-family:var(--fb);margin:0;display:inline}
.evhead{display:block;margin-top:.6rem;font-size:.82rem;font-weight:600;color:var(--navy)}
.evwarn{margin-top:.3rem;color:#8E2A37;font-weight:600}
.flags{list-style:none;padding:0;margin:0}
.flags li{padding:.8rem 0;border-top:1px solid var(--line);line-height:1.55;max-width:75ch}
.flags li:first-child{border-top:0}
.src{display:inline-block;font-size:.8rem;font-weight:600;border-radius:6px;padding:.1rem .5rem;margin-right:.5rem;background:var(--haze);color:var(--slate)}
.draft{border:1px dashed var(--grey);border-radius:12px;padding:1rem 1.2rem;background:#fff}
.draft .tag{display:inline-block;background:var(--amber);color:var(--ink);font-family:var(--fh);font-weight:700;font-size:.85rem;border-radius:6px;padding:.15rem .6rem;margin-bottom:.6rem}
.draft p{margin:.35rem 0;color:var(--ink);line-height:1.6}
.audit{display:grid;grid-template-columns:minmax(150px,220px) 1fr;gap:.5rem 1.2rem;margin:0;font-size:.92rem}
.audit dt{color:var(--grey)}.audit dd{margin:0;color:var(--ink);overflow-wrap:anywhere;font-variant-numeric:tabular-nums}
.stat-strip{display:grid;grid-template-columns:repeat(auto-fit,minmax(200px,1fr));gap:12px;margin:.6rem 0 1rem}
.stat{background:#fff;border:1px solid var(--line);border-radius:12px;padding:.9rem 1.1rem}
.stat b{display:block;font-family:var(--fh);font-weight:800;font-size:1.9rem;color:var(--navy);font-variant-numeric:tabular-nums}
.stat span{color:var(--slate);font-size:.9rem}
.pk{background:#fff;border:1px solid var(--line);border-radius:12px;margin:.55rem 0;overflow:hidden}
.pk summary{list-style:none;cursor:pointer;display:grid;grid-template-columns:70px 1fr auto;gap:.3rem 1rem;align-items:center;padding:.8rem 1rem;transition:background .15s}
.pk summary::-webkit-details-marker{display:none}
.pk summary:hover{background:var(--mist)}
.pk summary:focus-visible{outline:3px solid var(--amber);outline-offset:-3px}
.pk .id{font-family:var(--fh);font-weight:800;color:var(--navy)}
.pk .desc{color:var(--slate);font-size:.93rem}
.pk .body{padding:.2rem 1.1rem 1.1rem;border-top:1px solid var(--line)}
.pk .body p{max-width:68ch;line-height:1.6;margin:.7rem 0 .3rem}
.pk .meta{color:var(--grey);font-size:.88rem}
.sorting{display:grid;gap:10px;margin:1rem 0}
.sorting span{display:block;height:14px;border-radius:7px;background:linear-gradient(90deg,var(--haze),#fff,var(--haze));background-size:200% 100%;animation:sweep 1.4s linear infinite}
.sorting span:nth-child(2){animation-delay:.15s;width:88%}.sorting span:nth-child(3){animation-delay:.3s;width:72%}.sorting span:nth-child(4){animation-delay:.45s;width:56%}
@keyframes sweep{to{background-position:-200% 0}}
button[data-baseweb="tab"]{font-family:var(--fh)!important;font-weight:700!important;color:var(--grey)}
button[data-baseweb="tab"] p{font-family:var(--fh)!important;font-weight:700!important;color:var(--grey)!important}
button[data-baseweb="tab"][aria-selected="true"] p{color:var(--navy)!important}
[data-baseweb="tab-highlight"]{background:var(--amber)!important;height:3px!important}
[data-baseweb="tab-list"]{gap:.4rem;flex-wrap:wrap}
[data-testid="stFileUploaderDropzone"]{background:#fff;border:2px dashed var(--line);border-radius:12px;transition:border-color .2s,background .2s}
[data-testid="stFileUploaderDropzone"]:hover{border-color:var(--amber);background:var(--mist)}
[data-testid="stBaseButton-primary"],button[kind="primary"]{background:var(--amber)!important;color:var(--ink)!important;border:0!important;border-radius:6px!important;font-family:var(--fh)!important;font-weight:700!important;padding:.55rem 1.4rem!important;transition:transform .15s ease,box-shadow .15s ease}
[data-testid="stBaseButton-primary"]:hover:not(:disabled),button[kind="primary"]:hover:not(:disabled){transform:translateY(-1px);box-shadow:0 6px 16px rgba(245,166,35,.35)}
[data-testid="stBaseButton-primary"]:active:not(:disabled){transform:translateY(0)}
[data-testid="stBaseButton-primary"]:disabled,button[kind="primary"]:disabled{opacity:.45}
[data-testid="stBaseButton-primary"]:focus-visible,[data-baseweb="tab"]:focus-visible{outline:3px solid var(--navy)!important;outline-offset:2px}
@media (max-width:720px){
 .route{grid-template-columns:1fr}.plan{grid-template-columns:1fr}.stepper{grid-template-columns:1fr}
 .rule{grid-template-columns:1fr}.ev{grid-column:1}.audit{grid-template-columns:1fr}.audit dd{margin-bottom:.5rem}
 .lane-text{min-width:0}.lane-text small{white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
 .pk summary{grid-template-columns:1fr}.block-container{padding:1.4rem .9rem 4rem}
}
@media (prefers-reduced-motion:reduce){*,*:before,*:after{animation:none!important;transition:none!important}.lane.chosen .lane-glyph,.lane.chosen .lane-text{color:var(--oct)}}
"""


CSS += """
.prog{list-style:none;margin:.6rem 0 0;padding:0}
.prog li{display:grid;grid-template-columns:30px 1fr auto;align-items:center;gap:.85rem;padding:.5rem 0;border-bottom:1px solid var(--line)}
.prog li:last-child{border-bottom:0}
.prog .dot{width:28px;height:28px;border-radius:50%;box-sizing:border-box;border:2px solid var(--line);background:#fff;display:grid;place-items:center;color:var(--grey);font-weight:700;line-height:1}
.prog .done .dot{color:#fff;font-size:16px}
.prog .lab{color:var(--grey)}
.prog .st{font-size:.85rem;color:var(--grey);font-variant-numeric:tabular-nums}
.prog .done .dot{background:var(--green);border-color:var(--green)}
.prog .done .lab{color:var(--ink)}.prog .done .st{color:#1D5B40}
.prog .run .dot{border-color:var(--amber);border-top-color:transparent;animation:progspin .9s linear infinite}
.prog .run .lab{color:var(--ink);font-weight:600}.prog .run .st{color:var(--ink)}
.prog .skip .dot{background:var(--haze)}
.prog .fail .dot{background:var(--brick);border-color:var(--brick);color:#fff}
.prog .fail .lab,.prog .fail .st{color:var(--brick)}
.progcount{color:var(--slate);font-size:.95rem;margin:.2rem 0 0}
@keyframes progspin{to{transform:rotate(360deg)}}
"""

# the stages the pipeline reports (run_packs.run_one and ingest_pack.extract_live send these keys)
STAGES = [("intake", "Identifying the documents"), ("read", "Reading the documents"), ("tag", "Tagging the bank transactions"),
          ("sector", "Checking the business sector"), ("rules", "Applying the credit rules"), ("second", "Re-reading scanned evidence"),
          ("route", "Deciding the route"), ("summary", "Writing the summary and red flags")]
_STATE = {"pending": ("", "Waiting"), "running": ("run", "Working"), "done": ("done", "Done"), "skipped": ("skip", "Not needed"), "failed": ("fail", "Stopped")}
_TICK = "\u2713"


def progress_card(states: dict, finished: bool = False) -> str:
    """The checklist shown while a pack runs: one row per stage with a circle (green tick when done) and a word, never colour alone.
    states = {stage key: pending | running | done | skipped | failed}; a key that is missing counts as pending."""
    rows, n_done = [], 0
    for key, label in STAGES:
        stt = states.get(key, "pending")
        cls, word = _STATE.get(stt, _STATE["pending"])
        n_done += stt in ("done", "skipped")
        mark = _TICK if stt == "done" else ("\u2013" if stt == "skipped" else ("\u00d7" if stt == "failed" else ""))
        rows.append(f'<li class="{cls}"><span class="dot">{mark}</span><span class="lab">{E(label)}</span><span class="st">{E(word)}</span></li>')
    head = "Progress" if finished else "Working on it"
    note = f"{n_done} of {len(STAGES)} stages finished" + ("" if finished else ". This uses live model calls and can take a while. Keep this page open.")
    return f'<div class="card"><h3>{head}</h3><p class="progcount">{E(note)}</p><ol class="prog" aria-label="Stages">{"".join(rows)}</ol></div>'


def style_tag() -> str:
    return "<style>" + CSS + "</style>"


# ------------------------------------------------------------------ top of the page
def hero() -> str:
    return ('<section class="hero"><span class="badge"><i></i>Prototype, synthetic data only</span>'
            '<h1>Upload the documents. See where the application goes.</h1>'
            '<p>The rules decide. A person makes the final call.</p></section>')


def stepper() -> str:
    return ('<ol class="stepper"><li><b>Add the documents</b><br>PDF, CSV or JSON</li>'
            '<li><b>Check the plan</b><br>See how many model calls it needs</li>'
            '<li><b>Confirm and run</b><br>Then read the result</li></ol>')


def plan_card(plan: dict, cap: int, pack: str) -> str:
    total, pct = int(plan.get("total", 0)), 0
    pct = min(100, round(100 * total / cap)) if cap else 100
    parts = [("Intake", plan.get("intake")), ("Readers", plan.get("readers")), ("Bank tagging", plan.get("tagging")), ("Sector check", plan.get("sector")),
             ("Summary", plan.get("review")), ("Second reads", plan.get("second_reads"))]
    chips = "".join(f"<li>{E(n)} <b>{E(v)}</b></li>" for n, v in parts if v)
    if total == 0:
        lab = "Every answer for this pack is already saved, so nothing new is sent."
    else:
        lab = "model calls needed" if plan.get("exact") else "model calls (an estimate: retries and second reads can add more)"
    notes = "".join(f"<br>{E(n)}" for n in plan.get("notes", []))
    return (f'<div class="card"><div class="plan"><div><span class="plan-num">{total}</span><span class="plan-lab">{E(lab)}</span></div>'
            f'<div><div class="meter" role="img" aria-label="{total} of {cap} allowed calls"><span class="meter-fill" style="--w:{pct}%"></span></div>'
            f'<div class="plan-sub">Limit: {cap} calls for one pack. Pack {E(pack)}.{notes}</div></div>'
            f'<ul class="chips">{chips}</ul></div></div>')


def running() -> str:
    return ('<div class="card"><h3>Working on it</h3><p>The model is reading the documents, then the rules are applied. '
            'This uses live model calls and can take a while. Keep this page open.</p>'
            '<div class="sorting" aria-hidden="true"><span></span><span></span><span></span><span></span></div></div>')


def problem_card(title: str, lines: list[str]) -> str:
    return f'<div class="card"><h3>{E(title)}</h3>' + "".join(f"<p>{E(x)}</p>" for x in lines) + "</div>"


# ------------------------------------------------------------------ one result
def _vars(outcome: str) -> str:
    m = META.get(outcome, META["Refer: standard review"])
    return f"--oc:{m['colour']};--oct:{m['ink']};--tint:{m['tint']}"


def route_diagram(outcome: str, pack: str, routed_to: dict[str, str], company: str | None = None) -> str:
    """The one moment of motion: a dot travels from the application to the lane it was sent to, and the lane fills."""
    i = OUTCOMES.index(outcome) if outcome in OUTCOMES else 2
    lanes = ""
    for o in OUTCOMES:
        m = META[o]
        goes = routed_to.get(o, "")
        lanes += (f'<li class="lane{" chosen" if o == outcome else ""}"><span class="lane-fill"></span><span class="lane-glyph" aria-hidden="true">{E(m["glyph"])}</span>'
                  f'<span class="lane-text"><b>{E(o)}</b><small>Goes to: {E(goes)}</small></span></li>')
    return (f'<div class="route" style="{_vars(outcome)};--i:{i}"><div class="route-src"><b>Application received</b>{('<span class="route-co">' + E(company) + '</span>') if company else ''}<small>{E(pack)}</small></div>'
            f'<div class="route-body"><div class="route-rail"><i class="route-dot"></i></div><ol class="route-lanes">{lanes}</ol></div></div>')


def verdict(res: dict, routed_to: dict[str, str], usage: dict | None = None) -> str:
    o = res.get("outcome", "")
    audit = res.get("audit") or {}
    summ = (res.get("summary") or {})
    conf = res.get("confidence", "")
    reasons = res.get("confidence_reasons") or []
    why = audit.get("routing_reason") or ""
    u = ""
    if usage:
        t_in, t_out = f"{usage.get('tokens_in', 0):,}", f"{usage.get('tokens_out', 0):,}"
        u = (f'<div class="usage"><span>Model calls: {E(usage.get("calls"))}</span><span>Tokens in: {E(t_in)}</span>'
             f'<span>Tokens out: {E(t_out)}</span></div>')
    ask = ""
    if "amount_requested" in res:
        src = "".join(f'<span class="cosrc">{_evidence_line(e)}</span>' for e in (res.get("amount_requested_evidence") or [])[:1])
        ask = (f'<p class="company ask">Asking to borrow <b>{E(res["amount_requested"])}</b>{src}</p>' if res.get("amount_requested")
               else '<p class="company ask">Amount requested: <b class="miss">not found in the documents</b></p>')
    co = ""
    if res.get("company_name"):
        num = f' <span class="conum">({E(res["company_number"])})</span>' if res.get("company_number") else ""
        src = "".join(f'<span class="cosrc">{_evidence_line(e)}</span>' for e in (res.get("company_name_evidence") or [])[:1])
        note = f'<span class="conote">Check: {E(res["company_name_note"])}</span>' if res.get("company_name_note") else ""
        co = f'<p class="company"><b>{E(res["company_name"])}</b>{num}{src}{note}</p>'
    return (f'<div class="card" style="{_vars(o)}">{co}{ask}<div class="verdict"><h2>{E(o)}</h2>'
            f'<span class="chip" title="{E("; ".join(reasons))}">Confidence: {E(conf)}</span><span class="chip">Goes to: {E(res.get("routed_to") or routed_to.get(o, ""))}</span></div>'
            f'<p class="human">A person makes the final decision.</p><p class="summary">{E(summ.get("text"))}</p>'
            + (f'<p class="why">Why the rules chose this: {E(why)}</p>' if why else "") + u + "</div>")


def _evidence_line(ev: dict) -> str:
    page = ev.get("page")
    where = f"{E(ev.get('document'))}" + (f", page {E(page)}" if page is not None else "")
    chk = PAGE_CHECK.get(ev.get("page_check") or "", "")
    q = ev.get("quote")
    return where + (f" ({E(chk)})" if chk else "") + (f': <q>{E(q)}</q>' if q else "")


def rules_html(res: dict, labels: dict[str, str]) -> str:
    def block(title, rules):
        if not rules:
            return ""
        rows = ""
        for r in rules:
            word, cls = STATUS.get(r.get("status"), ("Not assessed", "na"))
            ev = "".join(f'<div class="ev">{_evidence_line(e)}</div>' for e in (r.get("evidence") or []))
            thr = f'<span class="thr">Policy: {E(r["threshold"])}</span>' if r.get("threshold") else ""
            note = f'<span class="note">{E(r["note"])}</span>' if r.get("note") else ""
            rows += (f'<div class="rule"><span><span class="pill {cls}">{word}</span></span><span><b>{E(labels.get(r.get("rule_id"), r.get("rule_id")))}</b>{note}</span>'
                     f'<span class="val">{E(r.get("value") or "")}{thr}</span>{ev}</div>')
        return f'<h3 style="font-family:var(--fh);color:var(--navy);margin:1rem 0 .2rem">{E(title)}</h3>{rows}'
    out = block("Hard rules", res.get("hard_rules")) + block("Soft rules", res.get("soft_rules")) + block("Cross-checks", res.get("contradictions"))
    na = res.get("not_assessed") or []
    if na:
        out += '<h3 style="font-family:var(--fh);color:var(--navy);margin:1.2rem 0 .3rem">What could not be checked</h3>' + "".join(f"<p>{E(x)}</p>" for x in na)
    return f'<div class="card">{out}</div>'


MONEY_FIGURES = {"revenue", "profit_before_tax", "existing_debt"}
_TWO = re.compile(r"^(.*?)[\s:]+(-?[\d,]+(?:\.\d+)?)\s+(-?[\d,]+(?:\.\d+)?)\s*$")


def _num(x):
    try:
        return float(str(x).replace("\u00a3", "").replace(",", ""))
    except ValueError:
        return None


def _gbp(n: str) -> str:
    """'11,000' -> '\u00a311,000'; a negative number keeps its sign in front of the pound sign."""
    return ("-" if n.startswith("-") else "") + "\u00a3" + n.lstrip("-")


def _money_line(ev: dict, card_value, check_column: bool) -> str:
    """Accounts line 'Profit before taxation 11,000 10,853' -> 'Profit before taxation: current year \u00a311,000, previous year \u00a310,853'.
    The first number is read as the current year (the usual layout; the accounts' own header was not recorded), so when the card's value
    matches the SECOND number instead, a warning is shown. The exact quote stays in the tooltip and in the saved result."""
    q = ev.get("quote") or ""
    m = _TWO.match(q)
    where = f"{E(ev.get('document'))}" + (f", page {E(ev.get('page'))}" if ev.get("page") is not None else "")
    chk = PAGE_CHECK.get(ev.get("page_check") or "", "")
    head = f'<span class="evwhere">{where}' + (f" ({E(chk)})" if chk else "") + "</span>"
    if not m:
        return f'<div class="evl" title="{E(q)}">{head}' + (f'<span class="evtxt">{E(q)}</span>' if q else "") + "</div>"
    label, cur, prev = m.group(1).strip(), m.group(2), m.group(3)
    warn = ""
    if check_column and _num(card_value) is not None and _num(card_value) == _num(prev) and _num(card_value) != _num(cur):
        warn = '<span class="evwarn">The card\'s figure matches the second column here, not the first. Check the accounts.</span>'
    return (f'<div class="evl" title="Exact quote: {E(q)}">{head}<span class="evtxt"><b>{E(label)}</b>: current year <b>{E(_gbp(cur))}</b>, '
            f'previous year {E(_gbp(prev))}</span>{warn}</div>')


_BAL = re.compile(r"^(\d{4})-(\d{2})-\d{2}\b.*\bbalance\s+(-?[\d,]+(?:\.\d+)?)\s*$")
_MONTHS = ["January", "February", "March", "April", "May", "June", "July", "August", "September", "October", "November", "December"]


def _where(ev: dict) -> str:
    chk = PAGE_CHECK.get(ev.get("page_check") or "", "")
    return f'<span class="evwhere">{E(ev.get("document"))}' + (f", page {E(ev.get('page'))}" if ev.get("page") is not None else "") + (f" ({E(chk)})" if chk else "") + "</span>"


def _balance_line(ev: dict) -> str:
    """One month-end balance: 'Balance at the end of August 2026: \u00a315,100.00' with its document and page. The bank line's description stays in the tooltip only."""
    q = ev.get("quote") or ""
    m = _BAL.match(q)
    if not m:
        return f'<div class="evl">{_evidence_line(ev)}</div>'
    month = f"{_MONTHS[int(m.group(2)) - 1]} {m.group(1)}"
    return f'<div class="evl" title="Exact quote: {E(q)}">{_where(ev)}<span class="evtxt">End of {E(month)}: <b>{E(_gbp(m.group(3)))}</b></span></div>'


def _score_line(ev: dict, i: int) -> str:
    """One director's score. The person's name in the quote is never shown (names are not used to judge applications); the exact quote stays in the saved result."""
    m = re.search(r"(\d+)\s*$", ev.get("quote") or "")
    return f'<div class="evl">{_where(ev)}<span class="evtxt">Director {i}: score <b>{E(m.group(1) if m else "not read")}</b></span></div>'


def _figure_card(k: dict) -> str:
    name, val, evs = k.get("name"), k.get("value"), k.get("evidence") or []
    body = f"<b>{E(val)}</b>" if val else '<b class="miss">Not found in the documents</b>'
    lines = ""
    if name in MONEY_FIGURES:
        multi = len(evs) > 1
        if multi:
            lines += '<span class="evhead">Added from these lines:</span>'
        lines += "".join(_money_line(e, val, check_column=not multi) for e in evs)
    elif name == "average_bank_balance" and evs:
        lines = f'<span class="evhead">Average of these {len(evs)} month-end balances:</span>' + "".join(_balance_line(e) for e in evs)
    elif name == "director_credit_scores" and evs:
        lines = "".join(_score_line(e, i) for i, e in enumerate(evs, 1))
    else:
        lines = "".join(f'<div class="evl">{_evidence_line(e)}</div>' for e in evs[:1])
    return f'<div class="fig"><span>{E(FIGURE_NAMES.get(name, name))}</span>{body}{lines}</div>'


def figures_html(res: dict) -> str:
    return '<div class="figs">' + "".join(_figure_card(k) for k in res.get("key_figures") or []) + "</div>"


def flags_html(res: dict) -> str:
    flags = res.get("red_flags") or []
    sf = res.get("soft_flags") or []
    items = "".join(f'<li><span class="src">{"Added by the rules" if f.get("source") == "system" else "Model opinion, not scored"}</span>{E(f.get("text"))}</li>' for f in flags)
    head = '<p style="color:var(--slate)">Recorded for the reviewer. These never change the outcome.</p>'
    soft = f'<p><b>Soft rule flags raised:</b> {E(", ".join(sf))}</p>' if sf else ""
    return f'<div class="card">{head}{soft}<ul class="flags">{items or "<li>No extra red flags recorded.</li>"}</ul></div>'


def draft_html(res: dict) -> str:
    d = res.get("drafts") or {}
    lines = (d.get("decline_sentences") or []) + (d.get("request_list") or [])
    if not lines:
        return '<div class="card"><p>No message is drafted for a referral. The reviewer picks the application up directly.</p></div>'
    return f'<div class="draft"><span class="tag">Draft, not sent</span>' + "".join(f"<p>{E(x)}</p>" for x in lines) + "</div>"


def _where_text(evs) -> str:
    e = (evs or [None])[0]
    if not e:
        return ""
    pg = f", page {e['page']}" if e.get("page") is not None else ""
    return f" ({e.get('document')}{pg})"


def audit_html(res: dict, usage: dict | None = None) -> str:
    a = res.get("audit") or {}
    summ = res.get("summary") or {}
    rules = (res.get("hard_rules") or []) + (res.get("soft_rules") or [])
    cnt = lambda st: sum(1 for r in rules if r.get("status") == st)
    co = " ".join(x for x in (res.get("company_name"), f'({res["company_number"]})' if res.get("company_number") else "") if x)
    amt = res.get("amount_requested")
    rows = [("Pack", res.get("pack_id")),
            ("Company", (co + _where_text(res.get("company_name_evidence"))) if co else "not found in the documents"),
            ("Amount requested", (amt + _where_text(res.get("amount_requested_evidence"))) if amt else "not found in the documents"),
            ("Decision", f'{res.get("outcome")}, goes to: {res.get("routed_to")}. Confidence: {res.get("confidence")}. A person makes the final decision.'),
            ("Why the rules chose this", a.get("routing_reason")),
            ("Rules checked", f"{cnt('pass')} passed, {cnt('fail')} failed, {cnt('unknown')} could not be assessed, out of {len(rules)}"),
            ("Policy version", f'{res.get("policy_version")} ({res.get("policy_hash")})'), ("Mode", a.get("mode")), ("Run time", a.get("run_time")),
            ("Model", a.get("model")),
            ("Summary written by", f'{summ.get("source")}, number check {summ.get("figure_check")}')]
    if usage:
        rows.append(("Model calls and tokens", "%s calls, %s in, %s out" % (usage.get("calls"), format(usage.get("tokens_in", 0), ","), format(usage.get("tokens_out", 0), ","))))
    rows.append(("Input files (hash)", "; ".join(f"{k}: {v}" for k, v in (a.get("input_hashes") or {}).items())))
    rows.append(("Not used in the decision", "names of people, nationality, gender, age and postcode (people's names are removed before any text goes to the model)"))
    if a.get("notes"):
        rows.append(("Notes", "; ".join(a["notes"])))
    if a.get("saved_answers_without_recorded_input"):
        rows.append(("Saved answers that could not be verified", ", ".join(a["saved_answers_without_recorded_input"])))
    return '<div class="card"><dl class="audit">' + "".join(f"<dt>{E(k)}</dt><dd>{E(v)}</dd>" for k, v in rows if v not in (None, "")) + "</dl></div>"


def log_table(rows: list[dict]) -> str:
    """The audit log as a table, newest first. A run that ended without a decision shows its status, never an outcome."""
    if not rows:
        return "<p>No runs recorded yet.</p>"
    head = "".join(f"<th>{E(h)}</th>" for h in ("When (UTC)", "Source", "Pack", "Company", "Amount", "Outcome", "Confidence", "Calls"))
    body = ""
    for r in sorted(rows, key=lambda x: x.get("logged_at") or "", reverse=True):
        outcome = r.get("outcome") or f'No decision ({r.get("status")})'
        cells = [(r.get("logged_at") or "").replace("T", " "), r.get("source"), r.get("pack_id"), r.get("company_name") or "", r.get("amount_requested") or "",
                 outcome, r.get("confidence") or "", "" if r.get("model_calls") is None else r.get("model_calls")]
        body += "<tr>" + "".join(f"<td>{E(c)}</td>" for c in cells) + "</tr>"
    return f'<div class="card" style="overflow-x:auto"><table class="logtab"><thead><tr>{head}</tr></thead><tbody>{body}</tbody></table></div>'


# ------------------------------------------------------------------ the test-pack browser
def stat_strip(stats: list[tuple[str, str]]) -> str:
    return '<div class="stat-strip">' + "".join(f'<div class="stat"><b>{E(v)}</b><span>{E(l)}</span></div>' for v, l in stats) + "</div>"


def pack_row(row: dict) -> str:
    """row: pack_id, description, agent_outcome (or None), expected_outcome, confidence, summary, routed_to, soft_flags."""
    got, want = row.get("agent_outcome"), row.get("expected_outcome")
    if got is None:
        return f'<details class="pk"><summary><span class="id">{E(row["pack_id"])}</span><span class="desc">{E(row.get("description"))}</span><span class="chip">No saved result</span></summary></details>'
    ok = got == want
    match = f'<span class="chip" style="--tint:{"#E3F3EA" if ok else "#FBECEE"}">{"Matches the key" if ok else "Differs from the key"}</span>'
    flags = f'<p class="meta">Soft flags: {E(", ".join(row["soft_flags"]))}</p>' if row.get("soft_flags") else ""
    return (f'<details class="pk"><summary><span class="id">{E(row["pack_id"])}</span><span class="desc">{E(row.get("description"))}</span>{match}</summary>'
            f'<div class="body"><p class="meta">Confidence: {E(row.get("confidence"))}. Goes to: {E(row.get("routed_to"))}. The key expected: {E(want)}.</p>'
            f'<p>{E(row.get("summary"))}</p>{flags}</div></details>')
