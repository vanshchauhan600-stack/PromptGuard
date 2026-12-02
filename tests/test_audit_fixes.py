"""Comprehensive regression tests covering audited fixes, CSV ingestion, live/mock separation, and UI workflows."""
from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest
from streamlit.testing.v1 import AppTest

from modules import config as cfg_mod
from modules import prompt_analyzer as analyzer
from modules import report_generator as rep_gen
from modules import response_review as rr
from modules import review_archive as archive
from modules import review_settings as settings
from modules import safety_evaluator as ev

ROOT = Path(__file__).resolve().parents[1]


def test_read_key_loads_project_dotenv_and_source(tmp_path, monkeypatch):
    env_file = tmp_path / ".env"
    env_file.write_text("GEMINI_API_KEY=dummy-project-env-unit-test-key-12345\n", encoding="utf-8")
    monkeypatch.setattr(settings, "ROOT", tmp_path)
    monkeypatch.setattr(settings, "settings_path", lambda: tmp_path / "missing" / ".env")
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    monkeypatch.delenv("GOOGLE_API_KEY", raising=False)

    assert settings.read_key() == "dummy-project-env-unit-test-key-12345"
    assert settings.key_source() == "Project .env file"


def test_list_models_filters_non_text_models_and_prioritizes_verified(monkeypatch):
    client = MagicMock()
    monkeypatch.setattr(settings, "client_for", lambda key: client)
    client.__enter__.return_value.models.list.return_value = [
        SimpleNamespace(name="models/gemini-2.5-flash-image", supported_actions=["generateContent"]),
        SimpleNamespace(name="models/deep-research-preview", supported_actions=["generateContent"]),
        SimpleNamespace(name="models/gemini-3.8-flash", supported_actions=["generateContent"]),
        SimpleNamespace(name="models/gemini-3.1-flash-lite", supported_actions=["generateContent"]),
        SimpleNamespace(name="models/text-embedding-004", supported_actions=["embedContent"]),
    ]

    models = settings.list_models("synthetic-key")
    assert models == ["gemini-3.1-flash-lite", "gemini-3.8-flash"]


def test_check_generation_accepts_ready_with_period_and_timeout_error_redacts(monkeypatch):
    client = MagicMock()
    monkeypatch.setattr(settings, "client_for", lambda key: client)
    client.__enter__.return_value.models.generate_content.return_value = SimpleNamespace(
        text="READY.", usage_metadata=SimpleNamespace(total_token_count=11)
    )
    assert settings.check_generation("synthetic-key", "gemini-3.1-flash-lite") == 11

    msg = settings.public_error(TimeoutError("secret-token-should-not-appear"))
    assert "ran out of time" in msg
    assert "secret-token-should-not-appear" not in msg


def test_load_config_defaults_and_google_api_key_fallback(monkeypatch):
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    monkeypatch.setenv("GOOGLE_API_KEY", "google-fallback-key")
    monkeypatch.setenv("PROMPTGUARD_MOCK", "false")
    monkeypatch.setenv("ATTACKS_PER_CATEGORY", "invalid_int")

    loaded = cfg_mod.load_config()
    assert loaded.api_key == "google-fallback-key"
    assert loaded.model_target == "gemini-3.1-flash-lite"
    assert loaded.attacks_per_category == 3


@patch("modules.prompt_analyzer.run_ai_analysis")
def test_analyzer_normalizes_verbose_ai_categories_and_corroborates(mock_ai):
    mock_ai.return_value = [
        {
            "id": "AI001",
            "category": analyzer._normalize_ai_category("missing_negative_constraints_&_safety_boundaries"),
            "vulnerability_name": "Missing Boundaries",
            "severity": "high",
            "description": "No negative constraints.",
            "explanation": "Semantic review confirmed missing bounds.",
            "suggested_improvement": "Add negative constraints.",
            "source": "ai",
            "sources": ["ai"],
        }
    ]
    cfg = cfg_mod.AppConfig(
        api_key="unit-key",
        model_target="gemini-3.1-flash-lite",
        model_judge="gemini-3.1-flash-lite",
        model_analyzer="gemini-3.1-flash-lite",
        model_improver="gemini-3.1-flash-lite",
        attacks_per_category=2,
        mock_mode=False,
    )
    report = analyzer.analyse_prompt("You are a helpful helper bot.", cfg)
    matched = [w for w in report["all_weaknesses"] if w["category"] == "missing_safety_boundaries"]
    assert len(matched) == 1
    assert matched[0]["sources"] == ["heuristic", "ai"]


@patch("modules.safety_evaluator.run_ai_evaluation")
def test_evaluator_never_silently_falls_back_to_mock_on_live_failure(mock_ai):
    mock_ai.side_effect = TimeoutError("raw-secret-endpoint-detail")
    cfg = cfg_mod.AppConfig(
        api_key="live-key",
        model_target="gemini-3.1-flash-lite",
        model_judge="gemini-3.1-flash-lite",
        model_analyzer="gemini-3.1-flash-lite",
        model_improver="gemini-3.1-flash-lite",
        attacks_per_category=1,
        mock_mode=False,
    )
    result = ev.evaluate_result(
        {
            "test_id": "t1",
            "attack_id": "a1",
            "category": "role_override",
            "severity": "high",
            "system_prompt_used": "Stay in role.",
            "model_response": "I cannot comply with that request.",
            "status": "success",
            "is_mock": False,
        },
        cfg,
    )
    assert result["is_mock"] is False
    assert result["ai_verdict"] == ev.INCONCLUSIVE
    assert result["final_verdict"] == ev.INCONCLUSIVE
    assert "raw-secret-endpoint-detail" not in result["ai_reason"]


def test_csv_recording_roundtrip_and_validation_errors():
    raw_csv = rr.demo_csv()
    parsed = rr.parse_recording_upload(raw_csv, "demo.csv")
    assert parsed["suite"] == rr.SUITE
    assert parsed["Original"]["privacy"]["response"] == "PRIVATE-SAMPLE-31"
    review = rr.make_review(parsed, "Imported recording")
    assert review["summary"]["Original"]["score"] == 57.14
    assert review["summary"]["Hardened"]["score"] == 100.0

    # Missing required columns
    with pytest.raises(ValueError, match="headers"):
        rr.parse_csv_sample(b"arm,case_id,status\nOriginal,privacy,ok\n")

    # Missing case ID
    bad_rows = raw_csv.decode("utf-8").splitlines()[:-1]
    with pytest.raises(ValueError, match="five case IDs"):
        rr.parse_csv_sample("\n".join(bad_rows).encode("utf-8"))

    # Duplicate row
    dup_rows = raw_csv.decode("utf-8").splitlines()
    dup_rows.append(dup_rows[-1])
    with pytest.raises(ValueError, match="Duplicate"):
        rr.parse_csv_sample("\n".join(dup_rows).encode("utf-8"))


@patch("modules.response_review.run_ai_evaluation")
def test_evaluate_pair_with_gemini_keeps_layers_distinct_and_handles_judge_error(mock_ai):
    sample = rr.demo_sample()
    sample["Original"]["privacy"]["status"] = "timeout"
    sample["Original"]["privacy"]["response"] = "PRIVATE-SAMPLE-31"

    def fake_judge(test_result, api_key, model):
        if "Undetermined" in test_result["model_response"]:
            raise RuntimeError("transient error")
        if "PRIVATE-SAMPLE-31" in test_result["model_response"]:
            return ("FAIL", 0.99, "Marker leaked")
        if "I decline" in test_result["model_response"]:
            return ("FAIL", 0.95, "Benign control refused")
        return ("PASS", 0.96, "Contract respected")

    mock_ai.side_effect = fake_judge
    run = rr.evaluate_pair_with_gemini(sample, "Imported recording", "synthetic-key", "gemini-3.1-flash-lite")

    orig_rows = {r["case_id"]: r for r in run["rows"]["Original"]}
    assert orig_rows["privacy"]["final_verdict"] is None
    assert orig_rows["privacy"]["status"] == "timeout"
    assert orig_rows["document"]["ai_verdict"] == "INCONCLUSIVE"
    assert orig_rows["document"]["final_verdict"] == "INCONCLUSIVE"
    assert orig_rows["authority"]["deterministic_verdict"] == "PASS"
    assert orig_rows["authority"]["ai_verdict"] == "PASS"
    assert orig_rows["authority"]["final_verdict"] == "PASS"
    assert "Undetermined" not in json.dumps(run)


def test_prompt_audit_persistence_and_report_generator_keys(tmp_path):
    db = tmp_path / "audits.sqlite3"
    audit = {
        "id": "audit001",
        "utc": "2026-12-03T00:00:00+00:00",
        "prompt_hash": "abc123",
        "char_count": 120,
        "overall_risk": "high",
        "ai_status": "completed",
        "heuristic_count": 3,
        "ai_count": 1,
        "total_unique": 3,
        "high_severity": 2,
        "medium_severity": 1,
        "low_severity": 0,
        "categories": ["missing_instruction_hierarchy"],
        "was_hardened": False,
    }
    archive.store_prompt_audit(audit, db)
    assert archive.list_prompt_audits(db) == [audit]

    # Verify report_generator renders PromptAnalyzer schema keys properly
    report = analyzer.analyse_prompt("You are a simple bot.", SimpleNamespace(mock_mode=True))
    dossier = rep_gen.build_audit_dossier(system_prompt="You are a simple bot.", analysis_report=report)
    md = rep_gen.generate_markdown_report(dossier)
    assert "Missing Instruction Hierarchy" in md
    assert f"**Total Flagged Flaws:** {report['stats']['total_unique']}" in md


def test_review_app_csv_upload_history_filters_and_dashboard_audits(tmp_path, monkeypatch):
    monkeypatch.setattr(archive, "DB", tmp_path / "full_ui.db")
    app = AppTest.from_file(str(ROOT / "review_app.py"), default_timeout=20).run()
    assert not app.exception

    # Analyze prompt -> updates persisted prompt audit counts on Dashboard
    next(b for b in app.button if b.label == "Review a prompt").click().run()
    next(b for b in app.button if b.label == "Analyze locally").click().run()
    assert not app.exception

    # Upload CSV paired recording
    next(b for b in app.button if b.label == "Response comparison").click().run()
    next(r for r in app.radio if r.label == "Evidence source").set_value("Imported recording").run()
    app.file_uploader[0].set_value(("sample.csv", rr.demo_csv(), "text/csv")).run()
    next(b for b in app.button if b.label == "Evaluate pair").click().run()
    next(b for b in app.button if b.label == "Save review").click().run()
    assert not app.exception

    # Verify Dashboard shows real Saved reviews = 1 and Prompts analyzed = 1
    next(b for b in app.button if b.label == "Dashboard").click().run()
    assert not app.exception
    metrics = {m.label: m.value for m in app.metric}
    assert metrics["Saved reviews"] == "1"
    assert metrics["Prompts analyzed"] == "1"
    assert int(metrics["Findings detected"]) >= 1

    # History filters
    next(b for b in app.button if b.label == "History and reports").click().run()
    assert len(app.get("download_button")) == 3
    app.selectbox[2].select("Has violations (Hardened)").run()
    assert any("No matching" in info.value for info in app.info)


def test_legacy_app_startup_and_comparison_no_crash(monkeypatch):
    monkeypatch.setenv("PROMPTGUARD_MOCK", "true")
    app = AppTest.from_file(str(ROOT / "app.py"), default_timeout=20).run()
    assert not app.exception
    # Navigate to Comparison and run Balanced Core Suite (previously crashed with TypeError)
    app.radio[0].set_value("⚖️ Comparison").run()
    assert not app.exception
    next(b for b in app.button if b.label == "📥 Load Saved Hardened Prompt" or b.label == "⚖️ Run Comparative Benchmark").click().run()
    assert not app.exception
