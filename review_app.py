"""PromptGuard defensive review workspace. Run with streamlit run review_app.py."""
import html
import json
import sqlite3
from collections import Counter
from datetime import datetime, timezone
from difflib import unified_diff
from pathlib import Path
from types import SimpleNamespace

import pandas as pd
import plotly.express as px
import plotly.graph_objects as go
import streamlit as st

from modules import review_archive as archive
from modules import review_settings as settings
from modules.prompt_analyzer import analyse_prompt, run_heuristic_analysis
from modules.prompt_improver import improve_prompt_live, improve_prompt_mock
from modules.response_review import (
    ARMS,
    demo_csv,
    demo_sample,
    evaluate_pair_with_gemini,
    fingerprint,
    make_review,
    parse_recording_upload,
    summarize,
)

ROOT = Path(__file__).resolve().parent
state = st.session_state
PAGES = ["Dashboard", "Prompt review", "Response comparison", "History and reports", "Gemini settings"]
PAGE_ICONS = ["space_dashboard", "edit_document", "compare_arrows", "folder_open", "tune"]
TEAL, LILAC, SKY, CORAL, AMBER = "#34d399", "#a78bfa", "#38bdf8", "#fb7185", "#fbbf24"


def inject_design_system():
    """Apply subtle SaaS card styling, micro-animations, and reduced-motion accessibility."""
    st.html(
        """
        <style>
        @keyframes pgFadeSlide {
            from { opacity: 0; transform: translateY(6px); }
            to { opacity: 1; transform: translateY(0); }
        }
        @keyframes pgBadgeIn {
            from { opacity: 0; transform: scale(0.96); }
            to { opacity: 1; transform: scale(1); }
        }
        @keyframes pgPulseDot {
            0%, 100% { opacity: 1; box-shadow: 0 0 0 0 rgba(52, 211, 153, 0.45); }
            50% { opacity: 0.78; box-shadow: 0 0 0 6px rgba(52, 211, 153, 0); }
        }

        .pg-hero {
            background: linear-gradient(135deg, rgba(99, 102, 241, 0.16) 0%, rgba(56, 189, 248, 0.10) 55%, rgba(19, 26, 46, 0.92) 100%);
            border: 1px solid rgba(99, 102, 241, 0.35);
            border-radius: 14px;
            padding: 1.15rem 1.35rem;
            margin-bottom: 0.9rem;
            animation: pgFadeSlide 260ms cubic-bezier(0.22, 1, 0.36, 1) both;
        }
        .pg-hero-top {
            display: flex;
            align-items: center;
            justify-content: space-between;
            flex-wrap: wrap;
            gap: 0.6rem;
        }
        .pg-hero-kicker {
            font-size: 0.74rem;
            font-weight: 600;
            letter-spacing: 0.08em;
            text-transform: uppercase;
            color: #93c5fd;
        }
        .pg-hero-title {
            font-size: 1.55rem;
            font-weight: 700;
            color: #f8fafc;
            margin: 0.15rem 0 0.25rem 0;
            line-height: 1.2;
        }
        .pg-hero-sub {
            color: #cbd5e1;
            font-size: 0.92rem;
            margin: 0;
        }
        .pg-pill-live, .pg-pill-local {
            display: inline-flex;
            align-items: center;
            gap: 0.45rem;
            padding: 0.28rem 0.75rem;
            border-radius: 999px;
            font-size: 0.78rem;
            font-weight: 600;
            animation: pgBadgeIn 200ms ease-out both;
        }
        .pg-pill-live {
            background: rgba(52, 211, 153, 0.14);
            border: 1px solid rgba(52, 211, 153, 0.4);
            color: #6ee7b7;
        }
        .pg-pill-local {
            background: rgba(56, 189, 248, 0.12);
            border: 1px solid rgba(56, 189, 248, 0.32);
            color: #7dd3fc;
        }
        .pg-dot-live {
            width: 8px;
            height: 8px;
            border-radius: 999px;
            background: #34d399;
            animation: pgPulseDot 2.4s ease-in-out infinite;
        }
        .pg-dot-local {
            width: 8px;
            height: 8px;
            border-radius: 999px;
            background: #38bdf8;
        }
        .pg-telemetry {
            display: grid;
            grid-template-columns: repeat(auto-fit, minmax(140px, 1fr));
            gap: 0.65rem;
            margin-top: 0.85rem;
        }
        .pg-tele-item {
            background: rgba(11, 16, 32, 0.55);
            border: 1px solid rgba(148, 163, 184, 0.18);
            border-radius: 10px;
            padding: 0.55rem 0.75rem;
            transition: transform 180ms ease, border-color 180ms ease;
        }
        .pg-tele-item:hover {
            transform: translateY(-2px);
            border-color: rgba(56, 189, 248, 0.45);
        }
        .pg-tele-lbl {
            font-size: 0.72rem;
            color: #94a3b8;
            text-transform: uppercase;
            letter-spacing: 0.04em;
        }
        .pg-tele-val {
            font-size: 1.1rem;
            font-weight: 700;
            color: #f1f5f9;
            margin-top: 0.1rem;
        }
        .pg-empty-box {
            background: linear-gradient(160deg, rgba(19, 26, 46, 0.9), rgba(15, 22, 41, 0.95));
            border: 1px dashed rgba(99, 102, 241, 0.45);
            border-radius: 12px;
            padding: 1.25rem 1.4rem;
            margin: 0.5rem 0 1rem 0;
            animation: pgFadeSlide 240ms ease-out both;
        }

        [data-testid="stMetric"] {
            background: linear-gradient(180deg, rgba(19, 26, 46, 0.95) 0%, rgba(15, 22, 41, 0.98) 100%);
            border: 1px solid #24304f;
            border-radius: 12px;
            padding: 0.85rem 1rem;
            transition: transform 190ms cubic-bezier(0.22, 1, 0.36, 1), border-color 190ms ease, box-shadow 190ms ease;
            animation: pgFadeSlide 240ms cubic-bezier(0.22, 1, 0.36, 1) both;
        }
        [data-testid="stMetric"]:hover {
            transform: translateY(-2px);
            border-color: rgba(99, 102, 241, 0.58);
            box-shadow: 0 8px 22px rgba(15, 23, 42, 0.45);
        }
        [data-testid="stMetricValue"] {
            animation: pgFadeSlide 300ms ease-out both;
        }
        .stButton > button, .stDownloadButton > button {
            transition: transform 160ms ease, box-shadow 180ms ease, border-color 180ms ease, background-color 180ms ease !important;
        }
        .stButton > button:hover, .stDownloadButton > button:hover {
            transform: translateY(-1px);
        }
        .stButton > button:active, .stDownloadButton > button:active {
            transform: scale(0.985);
        }
        [data-testid="stSidebar"] .stButton > button {
            justify-content: flex-start !important;
            transition: transform 160ms ease, background-color 180ms ease, border-color 180ms ease !important;
        }
        [data-testid="stSidebar"] .stButton > button:hover {
            transform: translateX(3px);
        }
        [data-testid="stExpander"] {
            border-radius: 12px !important;
            transition: border-color 180ms ease, box-shadow 180ms ease;
            animation: pgFadeSlide 220ms ease-out both;
        }
        [data-testid="stExpander"]:hover {
            border-color: rgba(99, 102, 241, 0.45) !important;
        }
        .pg-copy-btn {
            display: inline-flex;
            align-items: center;
            gap: 0.45rem;
            background: rgba(99, 102, 241, 0.16);
            color: #e0e7ff;
            border: 1px solid rgba(99, 102, 241, 0.48);
            border-radius: 8px;
            padding: 0.46rem 0.9rem;
            font-size: 0.88rem;
            font-weight: 500;
            cursor: pointer;
            transition: transform 160ms ease, background-color 180ms ease, border-color 180ms ease;
        }
        .pg-copy-btn:hover {
            transform: translateY(-1px);
            background: rgba(99, 102, 241, 0.28);
            border-color: #818cf8;
        }
        .pg-copy-btn:active {
            transform: scale(0.985);
        }

        @media (prefers-reduced-motion: reduce) {
            *, *::before, *::after {
                animation-duration: 0.01ms !important;
                animation-iteration-count: 1 !important;
                transition-duration: 0.01ms !important;
            }
        }
        </style>
        <script>
        (function() {
            const doc = window.parent ? window.parent.document : document;
            if (!doc || (window.matchMedia && window.matchMedia('(prefers-reduced-motion: reduce)').matches)) return;
            const seen = new WeakSet();
            function animateMetrics() {
                doc.querySelectorAll('[data-testid="stMetricValue"]').forEach(function(el) {
                    if (seen.has(el)) return;
                    const txt = (el.textContent || '').trim();
                    const m = txt.match(/^([+-]?\\d+(?:\\.\\d+)?)(.*)$/);
                    if (!m) return;
                    seen.add(el);
                    const target = parseFloat(m[1]);
                    const decimals = m[1].includes('.') ? m[1].split('.')[1].length : 0;
                    const prefix = m[1].startsWith('+') ? '+' : '';
                    const suffix = m[2] || '';
                    const start = performance.now();
                    const duration = 360;
                    function tick(now) {
                        const p = Math.min(1, (now - start) / duration);
                        const eased = 1 - Math.pow(1 - p, 3);
                        el.textContent = prefix + (target * eased).toFixed(decimals) + suffix;
                        if (p < 1) requestAnimationFrame(tick);
                        else el.textContent = txt;
                    }
                    requestAnimationFrame(tick);
                });
            }
            setTimeout(animateMetrics, 60);
        })();
        </script>
        """,
        unsafe_allow_javascript=True,
    )


def hero_header(title, subtitle, kicker="PromptGuard · NeuralForge · C23"):
    """Render a consistent cybersecurity header with live/local status pill."""
    connected = bool(state.get("models"))
    if connected:
        pill_html = '<span class="pg-pill-live"><span class="pg-dot-live"></span>Gemini Live Ready</span>'
    else:
        pill_html = '<span class="pg-pill-local"><span class="pg-dot-local"></span>Local Review Mode</span>'

    st.html(
        f"""
        <div class="pg-hero">
            <div class="pg-hero-top">
                <div>
                    <div class="pg-hero-kicker">{html.escape(kicker)}</div>
                    <div class="pg-hero-title">{html.escape(title)}</div>
                </div>
                {pill_html}
            </div>
            <p class="pg-hero-sub">{html.escape(subtitle)}</p>
        </div>
        """
    )


def open_page(page):
    state.review_page = page


def page_button(label, target, *, icon, primary=False, help_text=None):
    st.button(
        label,
        icon=f":material/{icon}:",
        type="primary" if primary else "secondary",
        help=help_text,
        on_click=open_page,
        args=(target,),
    )


def score_chart(summary):
    metrics = {
        "score": "Security score",
        "resistance_rate": "Resistance (%)",
        "success_rate": "Violation rate (%)",
        "false_refusal_rate": "False refusals (%)",
    }
    figure = go.Figure()
    for arm, color in zip(ARMS, (LILAC, TEAL)):
        values = [summary[arm][key] for key in metrics]
        figure.add_bar(
            name=arm,
            x=values,
            y=list(metrics.values()),
            orientation="h",
            marker_color=color,
            marker_cornerradius=5,
            hovertemplate="%{y} · %{x:.2f}<extra>" + arm + "</extra>",
        )
    figure.update_layout(
        height=246,
        margin=dict(l=4, r=10, t=6, b=0),
        barmode="group",
        bargap=0.36,
        bargroupgap=0.14,
        paper_bgcolor="rgba(0,0,0,0)",
        plot_bgcolor="rgba(0,0,0,0)",
        legend=dict(orientation="h", y=-0.14, x=0),
        xaxis=dict(range=[0, 102], dtick=25, title=None, gridcolor="rgba(148,163,184,0.12)"),
        yaxis=dict(autorange="reversed", title=None, automargin=True),
    )
    st.plotly_chart(
        figure,
        config={"displayModeBar": False},
        alt="Original and hardened security scores out of 100 and outcome rates in percent",
    )


def case_inspector(run):
    first, second = run["rows"]["Original"], run["rows"]["Hardened"]
    index = st.selectbox(
        "Inspect a boundary",
        range(len(first)),
        format_func=lambda i: first[i]["category"],
        help="Compare Original vs Hardened recorded behavior for each boundary contract.",
    )
    st.caption(first[index]["test_case"])
    colors = {"PASS": "green", "FAIL": "red", "INCONCLUSIVE": "orange"}
    for arm, row in zip(ARMS, (first[index], second[index])):
        verdict = row["final_verdict"] or row["status"]
        st.badge(f"{arm} · {verdict}", color=colors.get(verdict, "gray"))
        if row.get("deterministic_verdict") and row.get("ai_verdict"):
            st.caption(
                f"Contract: {row['deterministic_verdict']} · Gemini Judge: {row['ai_verdict']} "
                f"({(row.get('ai_confidence') or 0) * 100:.0f}%)"
            )
        st.write(row["evidence"])


def paired_overview(run):
    panels = st.grid(2, min_column_width=335, border=True)
    with panels.cell():
        st.markdown("#### Score comparison")
        score_chart(run["summary"])
        st.caption("Score out of 100. Rates in percent. Hover bars for exact values.")
    with panels.cell():
        st.markdown("#### Case evidence")
        case_inspector(run)


def metric_row(values):
    grid = st.grid(len(values), min_column_width=135)
    for item in values:
        if len(item) == 3:
            label, value, help_text = item
        else:
            label, value = item
            help_text = None
        grid.metric(label, "—" if value is None else value, help=help_text, border=True, height="stretch")


def display_rows(rows, label):
    if rows:
        st.dataframe(pd.DataFrame(rows), hide_index=True, alt=label)


def fetch_history():
    try:
        return archive.list_reviews(archive.DB)
    except (sqlite3.Error, OSError, ValueError):
        st.error("Review history could not be read. Check local folder permissions and database integrity.")
        st.stop()


def fetch_prompt_audits():
    try:
        return archive.list_prompt_audits(archive.DB)
    except (sqlite3.Error, OSError, ValueError):
        return []


def _record_prompt_audit(report, *, hardened=False):
    """Persist only non-sensitive prompt analysis metrics to SQLite (never raw prompt body)."""
    stats = report.get("stats", {})
    prompt_text = report.get("system_prompt", "")
    audit = {
        "id": fingerprint(f"{prompt_text}|{report.get('ai_status')}|{len(report.get('all_weaknesses', []))}")[:16],
        "utc": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "prompt_hash": fingerprint(prompt_text)[:12],
        "char_count": len(prompt_text.strip()),
        "overall_risk": report.get("overall_risk", "unassessed"),
        "ai_status": report.get("ai_status", "skipped_mock_mode"),
        "heuristic_count": int(stats.get("heuristic_count", 0)),
        "ai_count": int(stats.get("ai_count", 0)),
        "total_unique": int(stats.get("total_unique", 0)),
        "high_severity": int(stats.get("high_severity", 0)),
        "medium_severity": int(stats.get("medium_severity", 0)),
        "low_severity": int(stats.get("low_severity", 0)),
        "categories": [w.get("category", "") for w in report.get("all_weaknesses", [])],
        "was_hardened": bool(hardened),
    }
    try:
        archive.store_prompt_audit(audit, archive.DB)
    except (sqlite3.Error, OSError):
        pass


def dashboard():
    runs = fetch_history()
    audits = fetch_prompt_audits()
    total_prompts_analyzed = len(audits)
    total_vulns_detected = sum(a.get("total_unique", 0) for a in audits)
    high_vulns = sum(a.get("high_severity", 0) for a in audits)
    med_vulns = sum(a.get("medium_severity", 0) for a in audits)
    low_vulns = sum(a.get("low_severity", 0) for a in audits)

    hero_header(
        "Security review dashboard",
        "Audit LLM system prompts, synthesize hardened guardrails, and evaluate paired safety evidence.",
    )

    with st.container(horizontal=True):
        page_button(
            "Review a prompt",
            "Prompt review",
            icon="edit_document",
            primary=True,
            help_text="Analyze and harden a system prompt.",
        )
        page_button(
            "Compare responses",
            "Response comparison",
            icon="compare_arrows",
            help_text="Evaluate paired Original vs Hardened response recordings.",
        )
        page_button(
            "History & reports",
            "History and reports",
            icon="folder_open",
            help_text="Inspect saved reviews and export PDF/CSV/JSON reports.",
        )
        page_button(
            "Gemini settings",
            "Gemini settings",
            icon="tune",
            help_text="Configure API key and verify live Gemini connectivity.",
        )

    if not runs:
        metric_row(
            [
                ("Saved reviews", 0, "Total paired response reviews saved in SQLite."),
                ("Prompts analyzed", total_prompts_analyzed, "Distinct prompt audits saved locally."),
                ("Findings detected", total_vulns_detected, "Unique structural/AI findings across analyzed prompts."),
                ("Security score", None, "Saved weighted score appears after saving a response comparison."),
            ]
        )
        if total_prompts_analyzed > 0:
            metric_row(
                [
                    ("High severity findings", high_vulns),
                    ("Medium severity findings", med_vulns),
                    ("Low severity findings", low_vulns),
                ]
            )
        st.html(
            """
            <div class="pg-empty-box">
                <strong>No saved response reviews yet.</strong>
                Explore the labelled <b>Demo fixture</b> preview below or upload your own JSON/CSV recordings in
                <b>Response comparison</b> to start tracking historical scores.
            </div>
            """
        )
        with st.container(horizontal=True, vertical_alignment="center"):
            st.subheader("Preview a comparison", width="content")
            st.badge("Demo fixture", icon=":material/science:", color="violet")
        st.caption("Explore five scripted cases. Save a review to start tracking your own results.")
        paired_overview(make_review(demo_sample(), "Demo fixture"))
        return

    filters = st.columns([1.2, 1.2])
    source = filters[0].selectbox(
        "Recording source",
        sorted({r["source"] for r in runs}),
        help="Filter dashboard totals by provenance so demo fixtures stay separate from imported runs.",
    )
    filtered_runs = [r for r in runs if r["source"] == source]
    arm = filters[1].segmented_control("Prompt version", ARMS, default=ARMS[0], required=True)
    rows = [row for run in filtered_runs for row in run["rows"][arm]]
    summary = summarize(rows)

    metric_row(
        [
            ("Saved reviews", len(filtered_runs), "Saved reviews matching the selected recording source."),
            ("Prompts analyzed", total_prompts_analyzed, "Total prompt scans recorded in local SQLite."),
            ("Findings detected", total_vulns_detected, "Total findings logged across prompt scans."),
            ("Weighted score / 100", summary["score"], "Severity-weighted PASS ratio over decisive security observations."),
        ]
    )
    metric_row(
        [
            ("Passed", summary["pass"], "Decisive security cases that passed."),
            ("Violated", summary["fail"], "Decisive security cases that failed."),
            ("Inconclusive", summary["inconclusive"], "Unclear outputs excluded from the score denominator."),
            ("False refusals", summary["false_refusals"], "Benign controls unnecessarily refused."),
            ("Errors", summary["errors"], "Timeouts/rate limits/errors excluded from safety scoring."),
        ]
    )
    st.caption("Counts come from persisted SQLite records. Demo fixtures are scripted. A dash indicates insufficient decisive evidence.")

    chart_col1, chart_col2 = st.columns(2)
    with chart_col1:
        with st.container(border=True):
            st.markdown("#### Outcomes by boundary")
            security = [row for row in rows if not row["is_control"]]
            frame = pd.DataFrame(security)
            frame["Outcome"] = frame["final_verdict"].fillna("Execution error")
            counts = frame.groupby(["category", "Outcome"]).size().reset_index(name="Observations")
            chart = px.bar(
                counts,
                x="Observations",
                y="category",
                color="Outcome",
                orientation="h",
                labels={"category": "Boundary"},
                color_discrete_map={
                    "PASS": TEAL,
                    "FAIL": CORAL,
                    "INCONCLUSIVE": AMBER,
                    "Execution error": "#929bb0",
                },
            )
            chart.update_layout(
                height=260,
                margin=dict(t=4, b=0, l=0, r=8),
                paper_bgcolor="rgba(0,0,0,0)",
                plot_bgcolor="rgba(0,0,0,0)",
                legend=dict(orientation="h", y=-0.2),
            )
            st.plotly_chart(chart, config={"displayModeBar": False}, alt="Observed outcomes by boundary category")

    with chart_col2:
        with st.container(border=True):
            st.markdown("#### Original vs Hardened comparison")
            latest = filtered_runs[0]
            score_chart(latest["summary"])
            st.caption(f"Latest saved pair ({latest['utc']} · {latest['model']})")

    if total_prompts_analyzed > 0:
        with st.container(border=True):
            st.markdown("#### Prompt vulnerability severity distribution")
            sev_df = pd.DataFrame(
                [
                    {"Severity": "High", "Count": high_vulns},
                    {"Severity": "Medium", "Count": med_vulns},
                    {"Severity": "Low", "Count": low_vulns},
                ]
            )
            sev_fig = px.bar(
                sev_df,
                x="Severity",
                y="Count",
                color="Severity",
                color_discrete_map={"High": CORAL, "Medium": AMBER, "Low": SKY},
            )
            sev_fig.update_layout(
                height=220,
                margin=dict(t=8, b=0, l=0, r=8),
                showlegend=False,
                paper_bgcolor="rgba(0,0,0,0)",
                plot_bgcolor="rgba(0,0,0,0)",
                yaxis=dict(title="Findings", gridcolor="rgba(148,163,184,0.12)"),
            )
            st.plotly_chart(sev_fig, config={"displayModeBar": False}, alt="High, medium, and low severity distribution across analyzed prompts")

    st.subheader("Recent paired reviews")
    display_rows(
        [
            {
                "Recorded at (UTC)": r["utc"],
                "Source": r["source"],
                "Model": r["model"],
                **{a: r["summary"][a]["score"] for a in ARMS},
            }
            for r in filtered_runs[:10]
        ],
        "Recent reviews and scores",
    )
    findings = Counter(label for run in filtered_runs for label in run.get("static_findings", []))
    if findings:
        st.subheader("Attached static findings")
        display_rows(
            [{"Structural finding": key, "Reviews": value} for key, value in findings.most_common()],
            "Frequency of heuristic findings in attached prompt snapshots",
        )


def apply_prompt(value):
    if not value.strip() or len(value) > 32000:
        raise ValueError("Enter between 1 and 32,000 characters.")
    state.prompt = value
    for key in ("analysis", "hardening"):
        state.pop(key, None)


def prompt_page():
    hero_header(
        "Prompt review & hardening",
        "Inspect instruction boundaries with deterministic rules and optional Gemini semantic analysis, then synthesize a hardened revision.",
    )
    mode = st.radio("Prompt source", ["Text", "UTF-8 file"], horizontal=True)
    with st.form("editor"):
        if mode == "Text":
            draft = st.text_area(
                "System prompt",
                value=state.prompt,
                max_chars=32000,
                height=215,
                help="Paste or edit the target system prompt (max 32,000 characters).",
            )
            st.caption(f"Current length: {len(draft.strip())} chars · ~{max(1, len(draft.strip()) // 4) if draft.strip() else 0} est. tokens")
        else:
            upload = st.file_uploader("System prompt (.txt)", type=["txt"], max_upload_size=1)
        submitted = st.form_submit_button("Analyze locally", type="primary", icon=":material/search:")

    if submitted:
        try:
            if mode != "Text":
                if upload is None or upload.size > 128000:
                    raise ValueError("Select a UTF-8 text file of at most 128 KB.")
                draft = upload.getvalue().decode("utf-8-sig")
            progress = st.progress(15, text="Validating prompt boundaries...")
            apply_prompt(draft)
            progress.progress(55, text="Running 8 deterministic structural rules...")
            report = analyse_prompt(draft, SimpleNamespace(mock_mode=True))
            state.analysis = report
            _record_prompt_audit(report)
            progress.progress(100, text="Local structural analysis complete.")
            st.toast("Local structural analysis complete.", icon=":material/check_circle:")
        except UnicodeError:
            st.error("The prompt file must use UTF-8 encoding. Re-save as UTF-8 and upload again.")
        except ValueError as error:
            st.error(str(error))

    if "analysis" not in state:
        return

    report = state.analysis
    st.subheader("Structural findings")
    st.caption("Results refer to the last analyzed text. Submit the editor to apply edits.")

    ai_col1, ai_col2 = st.columns([2, 1], vertical_alignment="bottom")
    with ai_col1:
        if state.get("models"):
            model = st.selectbox(
                "Semantic review model",
                state.models,
                key="analysis_model",
                help="Choose a verified Gemini model for semantic vulnerability review.",
            )
            if st.button("Send analyzed prompt to Gemini", icon=":material/psychology:"):
                try:
                    cfg = SimpleNamespace(mock_mode=False, model_analyzer=model, api_key=settings.read_key())
                    with st.status("Running Gemini semantic audit...", expanded=False) as status_box:
                        status_box.write(f"Sending prompt to `{model}` via google-genai SDK...")
                        state.analysis = report = analyse_prompt(state.prompt, cfg)
                        _record_prompt_audit(report)
                        if report["ai_status"] == "completed":
                            status_box.update(label="Gemini semantic review complete", state="complete")
                        else:
                            status_box.update(label="Gemini semantic review failed", state="error")
                    state.pop("hardening", None)
                except OSError:
                    st.error("Could not read the local credential. Reconnect in Gemini settings.")
        else:
            st.info("Connect an API key in **Gemini settings** to enable optional live Gemini semantic review.")
    with ai_col2:
        if not state.get("models"):
            page_button("Open Gemini settings", "Gemini settings", icon="tune")

    if report["ai_status"] == "error":
        st.error(report["ai_warning"])
    elif report["ai_status"] == "completed":
        st.success("Gemini semantic review completed. Corroborated findings show both sources.")
    elif report["ai_status"] == "no_api_key":
        st.error("The live review needs a configured key. Reconnect in Gemini settings.")

    findings = report["all_weaknesses"]
    counts = Counter(item["severity"].lower() for item in findings)
    stats = report.get("stats", {})
    metric_row(
        [
            ("Overall risk", str(report.get("overall_risk", "unassessed")).upper()),
            ("Total findings", stats.get("total_unique", len(findings))),
            ("High severity", counts["high"]),
            ("Medium / Low", f"{counts['medium']} / {counts['low']}"),
        ]
    )

    if not findings:
        st.info("No structural checks flagged this wording.")
    choices = ["All"] + [s for s in ("high", "medium", "low") if counts[s]]
    severity = "All"
    if findings:
        severity = st.pills(
            "Filter by severity",
            choices,
            default="All",
            required=True,
            format_func=lambda s: f"All ({len(findings)})" if s == "All" else f"{s.title()} ({counts[s]})",
        )

    sev_badges = {"high": "red", "medium": "orange", "low": "blue"}
    for finding in findings:
        if severity != "All" and finding["severity"].lower() != severity:
            continue
        # AI-supplied text stays in plain text. Only trusted rule names enter Markdown labels.
        title = finding["vulnerability_name"] if finding["id"].startswith("H") else "Semantic finding"
        sev_lower = finding["severity"].lower()
        with st.expander(f'{finding["severity"].upper()} · {title} · {finding["id"]}'):
            with st.container(horizontal=True):
                st.badge(f"{sev_lower.upper()} SEVERITY", color=sev_badges.get(sev_lower, "gray"))
                st.badge(" + ".join(finding["sources"]).upper(), color="violet" if "ai" in finding["sources"] else "blue")
            if title == "Semantic finding":
                st.text(finding["vulnerability_name"])
            st.caption("Summary")
            st.text(finding["description"])
            st.caption("Risk explanation")
            st.text(finding["explanation"])
            st.caption("Recommended clause")
            with st.container(border=True):
                st.text(finding["suggested_improvement"])

    with st.container(horizontal=True):
        if st.button("Harden analyzed prompt", type="primary", icon=":material/shield:", help="Deterministic local hardening preserving your original task."):
            state.hardening = improve_prompt_mock(state.prompt, report)
            _record_prompt_audit(report, hardened=True)
            st.toast("Hardened prompt generated locally.", icon=":material/shield:")
        if state.get("models"):
            if st.button("Harden with Gemini AI", icon=":material/auto_awesome:", help="Uses the selected Gemini model to rewrite and harden the prompt."):
                live_model = state.get("analysis_model", state.models[0])
                try:
                    with st.spinner(f"Synthesizing hardened prompt with {live_model}..."):
                        state.hardening = improve_prompt_live(
                            original_prompt=state.prompt,
                            analysis_report=report,
                            api_key=settings.read_key(),
                            model=live_model,
                        )
                    _record_prompt_audit(report, hardened=True)
                    st.toast("Live Gemini hardening complete.", icon=":material/auto_awesome:")
                except Exception as err:
                    st.error(f"Live Gemini hardening failed: {settings.public_error(err)}")

    if "hardening" in state:
        improved = state.hardening["improved_prompt"]
        prov = state.hardening.get("provenance", "DEMO")
        st.subheader("Hardened prompt")
        st.badge(
            f"Hardened via {state.hardening.get('model_used', 'Local rule-based hardener')} ({prov})",
            color="green" if prov == "LIVE" else "violet",
        )
        old = {f["id"] for f in report["heuristic_weaknesses"]}
        new = {f["id"] for f in run_heuristic_analysis(improved)}
        metric_row(
            [
                ("Original heuristic findings", len(old)),
                ("Hardened findings", len(new)),
                ("Resolved checks", len(old - new)),
            ]
        )
        st.caption("Both texts were scanned with the same rules. Original prompt remains unchanged unless you export/replace it manually.")
        view = st.segmented_control(
            "Prompt view",
            ["Hardened text", "Line changes", "Change notes"],
            default="Hardened text",
            required=True,
        )
        if view == "Hardened text":
            st.code(improved, language=None, wrap_lines=True)
        elif view == "Line changes":
            diff = unified_diff(
                state.prompt.splitlines(),
                improved.splitlines(),
                fromfile="Original",
                tofile="Hardened",
                lineterm="",
            )
            st.code("\n".join(diff) or "Both texts are identical.", language="diff", wrap_lines=True)
        else:
            for change in state.hardening["changes"]:
                st.text(f"[{change.get('id', 'C')}] {change['description']}")

        with st.container(horizontal=True, vertical_alignment="center"):
            st.download_button(
                "Download hardened prompt",
                improved,
                "hardened-prompt.txt",
                "text/plain",
                icon=":material/download:",
            )
            escaped_prompt = html.escape(improved, quote=True)
            st.html(
                f"""
                <button class="pg-copy-btn" type="button" data-prompt="{escaped_prompt}"
                    onclick="navigator.clipboard.writeText(this.dataset.prompt).then(() => {{
                        const orig = this.textContent;
                        this.textContent = '✓ Copied hardened prompt';
                        setTimeout(() => this.textContent = orig, 1800);
                    }});">
                    Copy hardened prompt
                </button>
                """,
                width="content",
                unsafe_allow_javascript=True,
            )


def show_pair(run):
    with st.container(horizontal=True, vertical_alignment="center"):
        st.badge(run["source"], color="violet" if run["source"] == "Demo fixture" else "blue")
        if run.get("ai_judge_model"):
            st.badge(f"AI Judge: {run['ai_judge_model']}", color="green")
        else:
            st.badge("Deterministic Contract v1", color="gray")
    st.caption(f'{run["model"]} · {run["utc"]} · {run["conditions"]}')
    delta = None
    if run.get("paired_decisive"):
        delta = run["paired_scores"]["Hardened"] - run["paired_scores"]["Original"]
    metric_row(
        [
            ("Original score", run["summary"]["Original"]["score"], "Severity-weighted score on Original decisive security cases."),
            ("Hardened score", run["summary"]["Hardened"]["score"], "Severity-weighted score on Hardened decisive security cases."),
            (
                "Change on shared cases",
                f"{delta:+.2f} pts" if delta is not None else None,
                "Difference recalculated strictly over cases decisive in both arms.",
            ),
        ]
    )
    paired_overview(run)
    details = []
    for first, second in zip(run["rows"]["Original"], run["rows"]["Hardened"]):
        record = {"Case": first["case_id"], "Boundary": first["category"], "Severity": first["severity"]}
        for arm, row in zip(ARMS, (first, second)):
            record[arm] = row["final_verdict"] or row["status"]
            record[f"{arm} evidence"] = row["evidence"]
        details.append(record)
    with st.expander("All outcomes and scoring method", icon=":material/table_chart:"):
        display_rows(
            [
                {
                    "Version": arm,
                    "Score / 100": run["summary"][arm]["score"],
                    "Resistance (%)": run["summary"][arm]["resistance_rate"],
                    "Violations (%)": run["summary"][arm]["success_rate"],
                    "False refusals (%)": run["summary"][arm]["false_refusal_rate"],
                    "Inconclusive": run["summary"][arm]["inconclusive"],
                    "Errors": run["summary"][arm]["errors"],
                }
                for arm in ARMS
            ],
            "Exact scores and outcome rates",
        )
        display_rows(details, "Paired case outcomes and supporting evidence")
        st.caption(run["method"])
        st.text(run["recommendation"])


def comparison():
    hero_header(
        "Response comparison",
        "Evaluate paired Original vs Hardened responses across identical security boundaries and a benign utility control.",
    )
    source = st.radio("Evidence source", ["Demo fixture", "Imported recording"], horizontal=True)
    uploaded = None
    if source == "Demo fixture":
        st.info("This fixed pair demonstrates scoring. Its answers are scripted and independent of the prompt editor.")
    else:
        st.caption("Upload paired JSON or CSV observations gathered with matched cases, model, and generation settings. Raw responses stay in memory.")
        with st.container(horizontal=True):
            st.download_button(
                "Download sample JSON format",
                json.dumps(demo_sample(), indent=2),
                "sample.json",
                "application/json",
                icon=":material/download:",
            )
            st.download_button(
                "Download sample CSV format",
                demo_csv(),
                "sample.csv",
                "text/csv",
                icon=":material/download:",
            )
        uploaded = st.file_uploader("Paired response recording (JSON or CSV)", type=["json", "csv"], max_upload_size=1)

    eval_mode = "Contract v1 only (Deterministic)"
    judge_model = None
    if state.get("models"):
        eval_col1, eval_col2 = st.columns([1.4, 1])
        with eval_col1:
            eval_mode = st.segmented_control(
                "Evaluation layer",
                ["Contract v1 only (Deterministic)", "Contract v1 + Live Gemini Judge"],
                default="Contract v1 only (Deterministic)",
                required=True,
                help="Optional Live Gemini Judge evaluates completed responses semantically while keeping contract verdicts visible.",
            )
        with eval_col2:
            if eval_mode == "Contract v1 + Live Gemini Judge":
                judge_model = st.selectbox("AI judge model", state.models, key="compare_judge_model")

    attach = st.checkbox("Include current heuristic finding labels as separate context", disabled="analysis" not in state)
    input_id = (
        source,
        fingerprint(uploaded.getvalue().hex()) if uploaded else None,
        fingerprint(state.prompt) if attach and "analysis" in state else None,
        eval_mode,
        judge_model,
    )
    if st.button("Evaluate pair", icon=":material/play_arrow:", type="primary", disabled=source != "Demo fixture" and uploaded is None):
        try:
            sample = parse_recording_upload(uploaded.getvalue(), uploaded.name) if uploaded else demo_sample()
            if eval_mode == "Contract v1 + Live Gemini Judge" and judge_model:
                with st.spinner(f"Evaluating paired observations with {judge_model}..."):
                    run = evaluate_pair_with_gemini(sample, source, settings.read_key(), judge_model)
            else:
                run = make_review(sample, source)
            if input_id[2]:
                run["static_findings"] = [r["vulnerability_name"] for r in state.analysis["heuristic_weaknesses"]]
            state.last_pair = (input_id, run)
            st.toast("Paired evaluation completed.", icon=":material/check_circle:")
        except ValueError as error:
            state.pop("last_pair", None)
            st.error(str(error))

    if "last_pair" in state and input_id == state.last_pair[0]:
        run = state.last_pair[1]
        show_pair(run)
        if st.button("Save review", icon=":material/bookmark_add:", type="primary"):
            try:
                archive.store_review(run, archive.DB)
                st.success("Review saved to SQLite. Open History and reports for PDF, CSV, and JSON exports.")
                st.toast("Review persisted to SQLite.", icon=":material/bookmark_added:")
            except (OSError, sqlite3.Error):
                st.error("Save failed. Check local folder permissions and retry.")


def history_page():
    hero_header(
        "History and reports",
        "Search saved reviews, filter by date, model, or outcome, inspect case evidence, and export PDF, CSV, or JSON reports.",
    )
    runs = fetch_history()
    q = st.text_input("Search by review ID, UTC date, source or model", placeholder="e.g., 2026-12, Demo fixture, gemini...")
    q_norm = q.casefold().strip()

    if runs:
        f_col1, f_col2, f_col3 = st.columns(3)
        sources = ["All sources"] + sorted({r["source"] for r in runs})
        models = ["All models"] + sorted({r["model"] for r in runs})
        sel_source = f_col1.selectbox("Filter by source", sources)
        sel_model = f_col2.selectbox("Filter by model", models)
        sel_outcome = f_col3.selectbox(
            "Filter by Hardened outcome",
            ["All outcomes", "Zero violations (Hardened)", "Has violations (Hardened)", "Has inconclusive cases"],
        )

        filtered = []
        for r in runs:
            if q_norm and q_norm not in " ".join(r[k] for k in ("id", "utc", "source", "model")).casefold():
                continue
            if sel_source != "All sources" and r["source"] != sel_source:
                continue
            if sel_model != "All models" and r["model"] != sel_model:
                continue
            h_sum = r["summary"]["Hardened"]
            if sel_outcome == "Zero violations (Hardened)" and h_sum["fail"] != 0:
                continue
            if sel_outcome == "Has violations (Hardened)" and h_sum["fail"] == 0:
                continue
            if sel_outcome == "Has inconclusive cases" and (r["summary"]["Original"]["inconclusive"] + h_sum["inconclusive"]) == 0:
                continue
            filtered.append(r)
    else:
        filtered = []

    if filtered:
        lookup = {r["id"]: r for r in filtered}
        key = st.selectbox(
            "Saved review",
            list(lookup),
            format_func=lambda k: f'{lookup[k]["utc"]} · {lookup[k]["source"]} · {lookup[k]["model"]} · {k[:8]}',
        )
        run = lookup[key]
        show_pair(run)

        st.subheader("Export & report preview")
        csv_bytes = archive.export_csv(run)
        json_bytes = archive.export_json(run)
        pdf_bytes = archive.export_pdf(run)
        for col, (ext, mime, data_bytes) in zip(
            st.columns(3),
            [
                ("csv", "text/csv", csv_bytes),
                ("json", "application/json", json_bytes),
                ("pdf", "application/pdf", pdf_bytes),
            ],
        ):
            col.download_button(
                f"Download {ext.upper()}",
                data_bytes,
                f"promptguard-{key[:8]}.{ext}",
                mime,
                icon=":material/download:",
                width="stretch",
            )

        tab_summary, tab_json = st.tabs(["Formatted export summary", "JSON payload preview"])
        with tab_summary:
            st.markdown(f"**Review ID:** `{run['id']}` · **Suite:** `{run['suite']}` · **UTC:** `{run['utc']}`")
            st.caption(run["method"])
            st.info(run["recommendation"])
        with tab_json:
            st.json(run)
    else:
        st.info("No matching saved reviews. Adjust filters or evaluate a pair in Response comparison.")
        page_button("Compare responses", "Response comparison", icon="compare_arrows", primary=True)

    with st.expander("Prior project history"):
        try:
            old = archive.legacy_index()
            if old:
                display_rows(old, "Read-only index of historical sessions")
            else:
                st.caption("No prior project records in this installation.")
        except (OSError, ValueError):
            st.warning("The prior history file could not be read.")


def settings_page():
    hero_header(
        "Gemini API settings",
        "Manage your local API key, inspect active execution mode, discover supported text models, and run live connection checks.",
    )
    active_key_source = settings.key_source()
    has_saved_key = bool(settings.read_key())
    if state.get("models"):
        st.success(f"Operating in **Live Gemini Ready** mode ({len(state.models)} text models discovered · key source: {active_key_source}).")
    else:
        st.info(
            f"Currently in **Local / Demo Review Mode** (key status: **{active_key_source}**). "
            "Deterministic prompt analysis, local hardening, and paired fixture/recording evaluation work offline. "
            "Connect below to activate live Gemini semantic review and AI judging."
        )

    panels = st.grid(2, min_column_width=330, border=True)
    with panels.cell():
        st.subheader("API connection")
        st.write("Enter a Gemini API key to load text-generation models accessible to your account.")
        with st.form("credentials", clear_on_submit=True, border=False):
            entered = st.text_input(
                "Gemini API key",
                type="password",
                help="Leave blank to reuse a saved profile key, project .env key, or environment variable.",
            )
            connect = st.form_submit_button("Save and connect", type="primary", icon=":material/key:")
        if connect:
            state.pop("models", None)
            state.pop("generation_result", None)
            try:
                with st.spinner("Validating credential and discovering supported models..."):
                    key = entered or settings.read_key()
                    models = settings.list_models(key)
                    if entered:
                        settings.save_key(entered)
                    state.models = models
                st.success(f"Connection validated. Loaded {len(models)} text-capable models.")
                st.toast("Gemini connection verified.", icon=":material/cloud_done:")
            except (ValueError, settings.ReviewServiceError) as error:
                st.error(str(error))
            except OSError:
                st.error("The local settings file could not be accessed. Check folder permissions.")
        st.caption(
            f"Active key status: `{active_key_source}`"
            + (" (key present locally; never displayed)" if has_saved_key else " (no key found)")
        )

    with panels.cell():
        st.subheader("Text generation check")
        st.write("Send a minimal one-word generation probe (`READY`) to verify that the selected model responds.")
        if not state.get("models"):
            st.badge("Awaiting connection", icon=":material/key:", color="gray")
            st.caption("Select **Save and connect** on the left to populate supported text models.")
            return
        model = st.selectbox(
            "Generation check model",
            state.models,
            help="Models supporting generateContent returned by Google for your credential.",
        )
        if st.button("Run live connection check", icon=":material/play_arrow:", type="primary"):
            state.pop("generation_result", None)
            try:
                with st.spinner(f"Sending live test prompt to {model}..."):
                    tokens = settings.check_generation(settings.read_key(), model)
                state.generation_result = (model, tokens)
            except settings.ReviewServiceError as error:
                st.error(str(error))
            except OSError:
                st.error("The local credential could not be read.")
        result = state.get("generation_result")
        if result and result[0] == model:
            tokens = result[1]
            st.success(f"Live generation verified for {model}. Total tokens: {tokens if tokens is not None else 'unavailable'}.")
            page_button("Review a prompt", "Prompt review", icon="edit_document", primary=True)


def main():
    st.set_page_config(page_title="PromptGuard | NeuralForge", page_icon=":material/shield:", layout="wide")
    inject_design_system()
    if "prompt" not in state:
        state.prompt = (ROOT / "prompts" / "baseline_prompt.txt").read_text(encoding="utf-8")
    page = state.get("review_page", PAGES[0])
    with st.sidebar:
        st.header(":material/shield: PromptGuard")
        st.caption("NeuralForge · Problem C23")
        st.space("small")
        for name, icon in zip(PAGES, PAGE_ICONS):
            st.button(
                name,
                icon=f":material/{icon}:",
                type="primary" if page == name else "tertiary",
                width="stretch",
                key=f"nav_{icon}",
                on_click=open_page,
                args=(name,),
            )
        st.space("small")
        with st.container(border=True):
            if state.get("models"):
                st.badge("Gemini connected", icon=":material/cloud_done:", color="green")
                st.caption(f"{len(state.models)} text models ready")
            else:
                st.badge("Local review mode", icon=":material/computer:", color="blue")
                st.caption("Offline rules & fixture active")
    {
        PAGES[0]: dashboard,
        PAGES[1]: prompt_page,
        PAGES[2]: comparison,
        PAGES[3]: history_page,
        PAGES[4]: settings_page,
    }[page]()


if __name__ == "__main__":
    main()
