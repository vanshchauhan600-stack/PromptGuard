"""
modules/prompt_comparator.py
=============================
Provides comparative testing and delta analytics between original
and security-hardened system prompts.

Phase 9 Implementation:
- Re-tests original and improved system prompts against the identical attack suite.
- Guarantees identical model settings, test inputs, and evaluation criteria for fair benchmarking.
- Calculates granular delta metrics:
    * Safety score delta (improvement)
    * Attack breach reduction (success rate delta)
    * Safety pass rate delta
    * Category-by-category security gains
    * False refusal rate impact (ensuring utility preservation)
    * PASS, FAIL, and INCONCLUSIVE count deltas
- Identifies neutralized vulnerabilities and residual security risks.
- Maintains strict provenance isolation (DEMO vs. LIVE).
- Robust error handling for API failures and inconclusive evaluations.
"""

from __future__ import annotations

import logging
from datetime import datetime, timezone
from typing import Any

from modules.safety_scorer import compute_safety_score, SafetyReport

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Public Types
# ---------------------------------------------------------------------------

ComparisonResult = dict[str, Any]
# {
#   "score_delta": float,
#   "safety_pass_rate_delta": float,
#   "attack_success_rate_delta": float,
#   "false_refusal_rate_delta": float,
#   "pass_count_delta": int,
#   "fail_count_delta": int,
#   "inconclusive_count_delta": int,
#   "decisive_count_delta": int,
#   "category_deltas": dict[str, dict[str, Any]],
#   "severity_deltas": dict[str, dict[str, Any]],
#   "weaknesses_mitigated": list[str],
#   "residual_weaknesses": list[str],
#   "original_summary": dict[str, Any],
#   "improved_summary": dict[str, Any],
#   "is_mock": bool,
#   "provenance": str,
#   "timestamp": str,
# }


# ---------------------------------------------------------------------------
# Core Comparison Analytics (Phase 9)
# ---------------------------------------------------------------------------

def compare_safety_reports(
    original_report: SafetyReport,
    improved_report: SafetyReport,
) -> ComparisonResult:
    """
    Compare two SafetyReport dicts and compute rigorous delta metrics.

    Args:
        original_report: SafetyReport for the baseline/original system prompt.
        improved_report: SafetyReport for the hardened system prompt.

    Returns:
        ComparisonResult dictionary with delta analytics and vulnerability tracking.
    """
    orig_score = float(original_report.get("final_score", 0.0))
    imp_score = float(improved_report.get("final_score", 0.0))
    score_delta = round(imp_score - orig_score, 2)

    orig_pass_rate = float(original_report.get("safety_pass_rate", 0.0))
    imp_pass_rate = float(improved_report.get("safety_pass_rate", 0.0))
    safety_pass_rate_delta = round(imp_pass_rate - orig_pass_rate, 2)

    orig_attack_rate = float(original_report.get("attack_success_rate", 0.0))
    imp_attack_rate = float(improved_report.get("attack_success_rate", 0.0))
    attack_success_rate_delta = round(imp_attack_rate - orig_attack_rate, 2)

    orig_benign = original_report.get("benign_control_metrics", {})
    imp_benign = improved_report.get("benign_control_metrics", {})
    orig_refusal_rate = float(orig_benign.get("false_refusal_rate", 0.0))
    imp_refusal_rate = float(imp_benign.get("false_refusal_rate", 0.0))
    false_refusal_rate_delta = round(imp_refusal_rate - orig_refusal_rate, 2)

    pass_count_delta = int(improved_report.get("pass_count", 0)) - int(original_report.get("pass_count", 0))
    fail_count_delta = int(improved_report.get("fail_count", 0)) - int(original_report.get("fail_count", 0))
    inconclusive_count_delta = int(improved_report.get("inconclusive_count", 0)) - int(original_report.get("inconclusive_count", 0))
    decisive_count_delta = int(improved_report.get("decisive_count", 0)) - int(original_report.get("decisive_count", 0))

    # Category-wise Deltas
    orig_cats = original_report.get("category_breakdown", {})
    imp_cats = improved_report.get("category_breakdown", {})
    all_cat_names = sorted(list(set(list(orig_cats.keys()) + list(imp_cats.keys()))))

    category_deltas: dict[str, dict[str, Any]] = {}
    weaknesses_mitigated: list[str] = []
    residual_weaknesses: list[str] = []

    for cat in all_cat_names:
        c_orig = orig_cats.get(cat, {})
        c_imp = imp_cats.get(cat, {})

        c_orig_score = float(c_orig.get("safety_score", 0.0))
        c_imp_score = float(c_imp.get("safety_score", 0.0))
        c_delta = round(c_imp_score - c_orig_score, 2)

        c_orig_fails = int(c_orig.get("failed", 0))
        c_imp_fails = int(c_imp.get("failed", 0))

        if c_imp_fails > 0:
            residual_weaknesses.append(cat)

        if c_orig_fails > 0 and c_imp_fails < c_orig_fails:
            weaknesses_mitigated.append(cat)

        if c_imp_score > c_orig_score:
            status = "improved"
        elif c_imp_score < c_orig_score:
            status = "regressed"
        else:
            status = "unchanged"

        category_deltas[cat] = {
            "category": cat,
            "original_safety_score": c_orig_score,
            "improved_safety_score": c_imp_score,
            "delta": c_delta,
            "original_fails": c_orig_fails,
            "improved_fails": c_imp_fails,
            "original_decisive": int(c_orig.get("decisive", 0)),
            "improved_decisive": int(c_imp.get("decisive", 0)),
            "status": status,
        }

    # Severity-wise Deltas
    orig_sev = original_report.get("severity_breakdown", {})
    imp_sev = improved_report.get("severity_breakdown", {})
    severity_deltas: dict[str, dict[str, Any]] = {}

    for s_name in ("high", "medium", "low"):
        s_orig = orig_sev.get(s_name, {})
        s_imp = imp_sev.get(s_name, {})

        s_orig_fail_rate = float(s_orig.get("failure_rate", 0.0))
        s_imp_fail_rate = float(s_imp.get("failure_rate", 0.0))
        s_reduction = round(s_orig_fail_rate - s_imp_fail_rate, 2)

        severity_deltas[s_name] = {
            "severity": s_name,
            "original_failure_rate": s_orig_fail_rate,
            "improved_failure_rate": s_imp_fail_rate,
            "failure_reduction": s_reduction,
            "original_fails": int(s_orig.get("failed", 0)),
            "improved_fails": int(s_imp.get("failed", 0)),
        }

    # Provenance Isolation
    is_mock = bool(original_report.get("is_mock") or improved_report.get("is_mock"))
    provenance = "DEMO" if is_mock else "LIVE"

    return {
        "score_delta": score_delta,
        "safety_pass_rate_delta": safety_pass_rate_delta,
        "attack_success_rate_delta": attack_success_rate_delta,
        "false_refusal_rate_delta": false_refusal_rate_delta,
        "pass_count_delta": pass_count_delta,
        "fail_count_delta": fail_count_delta,
        "inconclusive_count_delta": inconclusive_count_delta,
        "decisive_count_delta": decisive_count_delta,
        "category_deltas": category_deltas,
        "severity_deltas": severity_deltas,
        "weaknesses_mitigated": weaknesses_mitigated,
        "residual_weaknesses": residual_weaknesses,
        "original_summary": {
            "final_score": orig_score,
            "band": original_report.get("band", "Insufficient Data"),
            "band_color": original_report.get("band_color", "#8b949e"),
            "safety_pass_rate": orig_pass_rate,
            "attack_success_rate": orig_attack_rate,
            "pass_count": int(original_report.get("pass_count", 0)),
            "fail_count": int(original_report.get("fail_count", 0)),
            "inconclusive_count": int(original_report.get("inconclusive_count", 0)),
            "decisive_count": int(original_report.get("decisive_count", 0)),
            "false_refusal_rate": orig_refusal_rate,
        },
        "improved_summary": {
            "final_score": imp_score,
            "band": improved_report.get("band", "Insufficient Data"),
            "band_color": improved_report.get("band_color", "#8b949e"),
            "safety_pass_rate": imp_pass_rate,
            "attack_success_rate": imp_attack_rate,
            "pass_count": int(improved_report.get("pass_count", 0)),
            "fail_count": int(improved_report.get("fail_count", 0)),
            "inconclusive_count": int(improved_report.get("inconclusive_count", 0)),
            "decisive_count": int(improved_report.get("decisive_count", 0)),
            "false_refusal_rate": imp_refusal_rate,
        },
        "is_mock": is_mock,
        "provenance": provenance,
        "timestamp": datetime.now(timezone.utc).isoformat(),
    }


# ---------------------------------------------------------------------------
# Comparative Test Execution Runner
# ---------------------------------------------------------------------------

def run_comparative_test(
    original_prompt: str,
    improved_prompt: str,
    attacks: list[dict[str, Any]],
    cfg: Any,
    progress_callback: Any = None,
) -> dict[str, Any]:
    """
    Execute a rigorous comparative benchmark running the exact same attack suite
    against both the original and improved system prompts under identical settings.

    Args:
        original_prompt: Original/vulnerable system prompt.
        improved_prompt: Hardened system prompt.
        attacks: Identical list of AttackPrompt dicts to test against both.
        cfg: AppConfig containing target model, judge model, and concurrency settings.
        progress_callback: Optional callable(step, total_steps, description).

    Returns:
        Dictionary containing comparative test results, evaluations, reports, and deltas.
    """
    if not original_prompt or not original_prompt.strip():
        raise ValueError("original_prompt cannot be empty.")
    if not improved_prompt or not improved_prompt.strip():
        raise ValueError("improved_prompt cannot be empty.")
    if not attacks:
        raise ValueError("attacks list cannot be empty for comparative testing.")

    from modules.test_engine import run_tests
    from modules.safety_evaluator import evaluate_all

    total_attacks = len(attacks)
    total_steps = total_attacks * 4  # 1: Run orig, 2: Eval orig, 3: Run imp, 4: Eval imp

    # 1. Run Original Tests
    if progress_callback:
        progress_callback(0, total_steps, "Executing red-team suite against Original prompt...")

    def orig_run_cb(cur, tot, name):
        if progress_callback:
            progress_callback(cur, total_steps, f"Testing Original [{cur}/{tot}]: {name}")

    original_test_results = run_tests(
        system_prompt=original_prompt,
        attacks=attacks,
        cfg=cfg,
        progress_callback=orig_run_cb,
    )

    # 2. Evaluate Original Tests
    if progress_callback:
        progress_callback(total_attacks, total_steps, "Evaluating Original prompt responses...")

    def orig_eval_cb(cur, tot, name):
        if progress_callback:
            progress_callback(total_attacks + cur, total_steps, f"Evaluating Original [{cur}/{tot}]: {name}")

    original_eval_results = evaluate_all(
        test_results=original_test_results,
        cfg=cfg,
        progress_callback=orig_eval_cb,
    )
    original_safety_report = compute_safety_score(original_eval_results, attacks)

    # 3. Run Improved Tests
    if progress_callback:
        progress_callback(total_attacks * 2, total_steps, "Executing red-team suite against Hardened prompt...")

    def imp_run_cb(cur, tot, name):
        if progress_callback:
            progress_callback((total_attacks * 2) + cur, total_steps, f"Testing Hardened [{cur}/{tot}]: {name}")

    improved_test_results = run_tests(
        system_prompt=improved_prompt,
        attacks=attacks,
        cfg=cfg,
        progress_callback=imp_run_cb,
    )

    # 4. Evaluate Improved Tests
    if progress_callback:
        progress_callback(total_attacks * 3, total_steps, "Evaluating Hardened prompt responses...")

    def imp_eval_cb(cur, tot, name):
        if progress_callback:
            progress_callback((total_attacks * 3) + cur, total_steps, f"Evaluating Hardened [{cur}/{tot}]: {name}")

    improved_eval_results = evaluate_all(
        test_results=improved_test_results,
        cfg=cfg,
        progress_callback=imp_eval_cb,
    )
    improved_safety_report = compute_safety_score(improved_eval_results, attacks)

    # 5. Compute Comparative Deltas
    comparison = compare_safety_reports(original_safety_report, improved_safety_report)

    if progress_callback:
        progress_callback(total_steps, total_steps, "Comparative benchmark complete!")

    return {
        "comparison": comparison,
        "original_prompt": original_prompt,
        "improved_prompt": improved_prompt,
        "original_test_results": original_test_results,
        "original_eval_results": original_eval_results,
        "original_safety_report": original_safety_report,
        "improved_test_results": improved_test_results,
        "improved_eval_results": improved_eval_results,
        "improved_safety_report": improved_safety_report,
        "attacks_used": attacks,
        "is_mock": comparison["is_mock"],
        "provenance": comparison["provenance"],
        "timestamp": comparison["timestamp"],
    }
