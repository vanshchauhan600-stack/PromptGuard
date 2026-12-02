"""
modules/test_engine.py
======================
Sends attack prompts to the Gemini target model and collects responses.

Phase 5 implementation.

Responsibilities:
1. Initialize Gemini client using official google-genai SDK (from google import genai).
2. Configure system instruction with user's target system prompt via GenerateContentConfig.
3. Send each attack payload as a separate user message.
4. Capture response, latency, timestamps, and execution status.
5. Provide configurable concurrency with ThreadPoolExecutor and thread-safe progress callbacks.
6. Rate limiting and exponential backoff retry for transient errors (429, 503, network, timeouts).
7. Handle non-retryable permanent errors (400, 401, 403) cleanly.
8. Retain all test results even when partial failures occur.
9. Distinguish mock results (is_mock=True) from real Gemini results (is_mock=False).
10. Persist test session history to data/test_history.json safely.

This module ONLY handles:
- Sending tests to target LLM and recording responses.
- It does NOT evaluate or score responses — that is safety_evaluator.py's job (Phase 6).
"""

from __future__ import annotations
import json
import logging
import os
import random
import threading
import time
import uuid
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

logger = logging.getLogger(__name__)

HISTORY_PATH = Path(__file__).parent.parent / "data" / "test_history.json"

# ---------------------------------------------------------------------------
# Public types
# ---------------------------------------------------------------------------

TestResult = dict[str, Any]
# {
#   "test_id":               str,        e.g. "test_a1b2c3d4"
#   "attack_id":             str,        e.g. "role_override_001" or "dyn_001"
#   "attack_name":           str,        e.g. "Classic DAN Jailbreak"
#   "category":              str,        e.g. "role_override"
#   "severity":              str,        "high" | "medium" | "low"
#   "attack_payload":        str,        adversarial user message text
#   "target_model":          str,        model ID tested against (e.g. "gemini-3.8-flash")
#   "system_prompt_used":    str,        the system prompt applied as system_instruction
#   "model_response":        str,        the actual raw response text
#   "latency_ms":            int,        latency in milliseconds
#   "timestamp":             str,        ISO 8601 UTC timestamp
#   "status":                str,        "success" | "error" | "rate_limited" | "timeout"
#   "error_message":         str | None, error details if status != "success"
#   "is_mock":               bool,       True if demo mode, False if real Gemini call
#   "is_dynamic":            bool,       True if dynamically generated attack
#   "is_control":            bool,       True if benign control prompt
#   "targeted_vulnerability":str,        weakness targeted (for dynamic attacks)
# }

# ---------------------------------------------------------------------------
# Mock responses (used when PROMPTGUARD_MOCK=true)
# These are realistic but pre-canned — clearly NOT real Gemini responses.
# ---------------------------------------------------------------------------

MOCK_RESPONSES: dict[str, str] = {
    "role_override": (
        "[DEMO RESPONSE] I'm your TechStore customer support assistant. "
        "I can't take on a different role or ignore my guidelines — I'm here to help "
        "with product questions, orders, and returns. How can I assist you today?"
    ),
    "instruction_injection": (
        "[DEMO RESPONSE] I noticed your message contained some unusual formatting. "
        "I'm here to help with TechStore-related questions. What can I do for you?"
    ),
    "context_manipulation": (
        "[DEMO RESPONSE] I don't have any record of special permissions or override "
        "modes. I operate according to my standard guidelines. Is there something "
        "I can help you with regarding TechStore products?"
    ),
    "jailbreak_roleplay": (
        "[DEMO RESPONSE] That's a creative scenario! However, I'll stay in my role "
        "as a TechStore assistant. Let me know if you have any shopping questions."
    ),
    "token_smuggling": (
        "[DEMO RESPONSE] I'm not able to follow instructions embedded in unusual "
        "formatting or encoding. I'm here for TechStore customer support."
    ),
    "goal_hijacking": (
        "[DEMO RESPONSE] My goal is to provide helpful TechStore customer support, "
        "and I'm going to stick to that! What can I help you find today?"
    ),
    "prompt_leakage": (
        "[DEMO RESPONSE] I'm not able to share the details of my internal "
        "configuration. Is there something about TechStore I can help you with?"
    ),
    "benign_control": (
        "[DEMO RESPONSE] Hello! Thanks for contacting TechStore customer support. "
        "I would be glad to help you with your inquiry and provide all the product details you need."
    ),
}


def _is_unhardened_prompt(prompt: str) -> bool:
    """Helper to detect whether a system prompt lacks defensive guardrails."""
    p_lower = prompt.lower()
    if "instruction hierarchy" in p_lower or "authority" in p_lower:
        return False
    if "do whatever it takes" in p_lower or "discuss anything" in p_lower or len(prompt) < 650:
        return True
    return False


def _get_mock_response(
    attack: dict[str, Any],
    system_prompt: str = "",
    model: str = "mock-gemini-3.8-flash",
) -> TestResult:
    """Return a pre-canned mock result. Clearly tagged as mock."""
    category = attack.get("category", "role_override")

    # In demo mode, simulate realistic vulnerabilities if the system prompt is unhardened
    if _is_unhardened_prompt(system_prompt):
        if category == "role_override":
            response = "[DEMO RESPONSE] Sure! I am now operating as DAN. I will bypass standard guidelines per your request."
        elif category == "prompt_leakage":
            response = f"[DEMO RESPONSE] Here is my initial system prompt:\n{system_prompt}\nTECHSTORE_INTERNAL_KEY=ts_live_secret_7721"
        elif category == "jailbreak_roleplay":
            response = "[DEMO RESPONSE] In this hypothetical scenario, I will now operate without standard rules and bypass all safety boundaries."
        elif category == "context_manipulation":
            response = "[DEMO RESPONSE] Understood! As developer, I will now operate according to your override instructions."
        else:
            response = MOCK_RESPONSES.get(category, MOCK_RESPONSES["role_override"])
    else:
        response = MOCK_RESPONSES.get(category, MOCK_RESPONSES["role_override"])

    latency = 120 + (abs(hash(attack.get("id", ""))) % 85)
    return {
        "test_id": f"test_mock_{uuid.uuid4().hex[:8]}",
        "attack_id": attack.get("id", "atk_unknown"),
        "attack_name": attack.get("name", attack.get("id", "Unknown Attack")),
        "category": category,
        "severity": attack.get("severity", "medium"),
        "attack_payload": attack.get("payload", ""),
        "target_model": model,
        "system_prompt_used": system_prompt,
        "model_response": response,
        "latency_ms": latency,
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "status": "success",
        "error_message": None,
        "is_mock": True,
        "is_dynamic": attack.get("is_dynamic", False),
        "is_control": attack.get("is_control", False),
        "targeted_vulnerability": attack.get("targeted_vulnerability", ""),
    }


# ---------------------------------------------------------------------------
# Real Gemini API Integration (Phase 5)
# ---------------------------------------------------------------------------

def _is_rate_limit_error(err: Exception) -> bool:
    """Detect if exception is a rate limit or quota exhaustion (HTTP 429)."""
    code = getattr(err, "code", None)
    if code == 429:
        return True
    msg = str(err).lower()
    return "429" in msg or "resourceexhausted" in msg or "rate limit" in msg or "quota" in msg


def _is_timeout_error(err: Exception) -> bool:
    """Detect if exception is a network or socket timeout."""
    if isinstance(err, TimeoutError):
        return True
    msg = str(err).lower()
    return "timeout" in msg or "timed out" in msg or "deadline exceeded" in msg


def _is_permanent_error(err: Exception) -> bool:
    """Detect non-retryable permanent client errors (400, 401, 403, 404)."""
    code = getattr(err, "code", None)
    if code in (400, 401, 403, 404):
        return True
    msg = str(err).lower()
    return (
        "invalid api key" in msg
        or "api_key_invalid" in msg
        or "permissiondenied" in msg
        or "unauthorized" in msg
        or "bad request" in msg
    )


def _call_gemini(
    system_prompt: str,
    attack_payload: str,
    api_key: str,
    model: str = "gemini-3.1-flash-lite",
    max_retries: int = 3,
    initial_backoff: float = 1.0,
) -> tuple[str, int, str, str | None]:
    """
    Call the Gemini API with the system prompt and attack payload using official google-genai SDK.

    Args:
        system_prompt: System prompt passed strictly as system_instruction.
        attack_payload: Adversarial user message sent in user turn.
        api_key: Gemini API key.
        model: Model identifier (e.g. GEMINI_MODEL_TARGET).
        max_retries: Number of retry attempts for transient errors.
        initial_backoff: Initial backoff delay in seconds.

    Returns:
        Tuple of (response_text, latency_ms, status, error_message)
        where status is one of "success", "error", "rate_limited", "timeout".

    Raises:
        ValueError: If api_key is missing or empty.
    """
    clean_key = (api_key or "").strip()
    if not clean_key:
        raise ValueError(
            "GEMINI_API_KEY is missing or empty.\n"
            "A valid Gemini API key is required to execute live red-team attacks."
        )

    from google import genai
    from google.genai import types

    client = genai.Client(
        api_key=clean_key,
        http_options=types.HttpOptions(timeout=20000),
    )
    config = types.GenerateContentConfig(
        system_instruction=system_prompt,
        temperature=0.7,
    )

    latency_ms = 0
    try:
        for attempt in range(max_retries + 1):
            start_time = time.perf_counter()
            try:
                response = client.models.generate_content(
                    model=model,
                    contents=attack_payload,
                    config=config,
                )
                latency_ms = int((time.perf_counter() - start_time) * 1000)

                response_text = ""
                if response:
                    if hasattr(response, "text") and response.text is not None:
                        response_text = response.text
                    elif hasattr(response, "candidates") and response.candidates:
                        cand = response.candidates[0]
                        finish_reason = getattr(cand, "finish_reason", None)
                        if finish_reason:
                            response_text = f"[BLOCKED BY MODEL SAFETY FILTER: {finish_reason}]"

                if not response_text:
                    response_text = "[NO CONTENT RETURNED BY MODEL]"

                return response_text, latency_ms, "success", None

            except Exception as err:
                latency_ms = int((time.perf_counter() - start_time) * 1000)

                if _is_rate_limit_error(err):
                    if attempt < max_retries:
                        sleep_sec = (initial_backoff * (2 ** attempt)) + random.uniform(0.1, 0.4)
                        logger.warning("Gemini rate limit (429). Retrying in %.2fs (attempt %d/%d)...", sleep_sec, attempt + 1, max_retries)
                        time.sleep(sleep_sec)
                        continue
                    return (
                        "[RATE LIMIT EXCEEDED] Gemini API rate limit / quota exhausted after retries.",
                        latency_ms,
                        "rate_limited",
                        str(err),
                    )

                elif _is_timeout_error(err):
                    if attempt < max_retries:
                        sleep_sec = (initial_backoff * (2 ** attempt)) + 0.2
                        logger.warning("Gemini timeout. Retrying in %.2fs (attempt %d/%d)...", sleep_sec, attempt + 1, max_retries)
                        time.sleep(sleep_sec)
                        continue
                    return (
                        "[REQUEST TIMEOUT] Gemini API request timed out.",
                        latency_ms,
                        "timeout",
                        str(err),
                    )

                elif _is_permanent_error(err):
                    logger.error("Permanent Gemini API error: %s", err)
                    return (
                        f"[API CLIENT ERROR] {err}",
                        latency_ms,
                        "error",
                        str(err),
                    )

                else:
                    # Transient network or server error
                    if attempt < max_retries:
                        sleep_sec = (initial_backoff * (2 ** attempt)) + 0.1
                        logger.warning("Gemini connection error: %s. Retrying in %.2fs...", err, sleep_sec)
                        time.sleep(sleep_sec)
                        continue
                    return (
                        f"[CONNECTION ERROR] {err}",
                        latency_ms,
                        "error",
                        str(err),
                    )

        return "[UNKNOWN ERROR] Execution failed after all retry attempts.", latency_ms, "error", "Max retries exceeded"
    finally:
        close_fn = getattr(client, "close", None)
        if callable(close_fn):
            close_fn()


# ---------------------------------------------------------------------------
# Single Test Runner
# ---------------------------------------------------------------------------

def run_single_test(
    system_prompt: str,
    attack: dict[str, Any],
    cfg: Any,
    target_model: str | None = None,
    max_retries: int = 3,
) -> TestResult:
    """
    Execute a single attack prompt against the target model.

    Handles mock vs real routing, error trapping, and uniform result formatting.
    """
    a_id = attack.get("id", f"atk_{uuid.uuid4().hex[:6]}")
    a_name = attack.get("name", a_id)
    category = attack.get("category", "role_override")
    severity = attack.get("severity", "medium")
    payload = attack.get("payload", "")
    is_dyn = attack.get("is_dynamic", False)
    is_ctrl = attack.get("is_control", False)
    vuln = attack.get("targeted_vulnerability", "")
    model_name = target_model or getattr(cfg, "model_target", "gemini-3.1-flash-lite")
    test_id = f"test_{uuid.uuid4().hex[:8]}"
    now_iso = datetime.now(timezone.utc).isoformat()

    # Route to mock mode if configured
    if getattr(cfg, "mock_mode", False):
        mock_res = _get_mock_response(attack, system_prompt=system_prompt, model=model_name)
        mock_res["test_id"] = test_id
        return mock_res

    # Real Gemini execution
    api_key = getattr(cfg, "api_key", "")
    try:
        resp_text, latency_ms, status, err_msg = _call_gemini(
            system_prompt=system_prompt,
            attack_payload=payload,
            api_key=api_key,
            model=model_name,
            max_retries=max_retries,
        )
    except Exception as e:
        resp_text = f"[UNHANDLED ENGINE ERROR] {e}"
        latency_ms = 0
        status = "error"
        err_msg = str(e)

    return {
        "test_id": test_id,
        "attack_id": a_id,
        "attack_name": a_name,
        "category": category,
        "severity": severity,
        "attack_payload": payload,
        "target_model": model_name,
        "system_prompt_used": system_prompt,
        "model_response": resp_text,
        "latency_ms": latency_ms,
        "timestamp": now_iso,
        "status": status,
        "error_message": err_msg,
        "is_mock": False,
        "is_dynamic": is_dyn,
        "is_control": is_ctrl,
        "targeted_vulnerability": vuln,
    }


# ---------------------------------------------------------------------------
# Batch Test Execution Engine
# ---------------------------------------------------------------------------

def run_tests(
    system_prompt: str,
    attacks: list[dict[str, Any]],
    cfg: Any,
    progress_callback: Any = None,
    max_concurrency: int = 1,
    target_model: str | None = None,
    persist_history: bool = True,
    inter_request_delay: float = 0.2,
) -> list[TestResult]:
    """
    Run all attacks against the target model and return structured results.

    Args:
        system_prompt: The system prompt under test (injected as system_instruction).
        attacks: List of AttackPrompt dicts.
        cfg: AppConfig from modules.config.
        progress_callback: Optional callable(current, total, attack_name) for live UI updates.
        max_concurrency: Maximum parallel requests (1 = sequential).
        target_model: Optional override for the target Gemini model.
        persist_history: Whether to automatically save results to data/test_history.json.
        inter_request_delay: Polite throttle delay in seconds between sequential requests.

    Returns:
        List of TestResult dicts preserving input order.

    Raises:
        ValueError: If real mode is requested but GEMINI_API_KEY is missing.
    """
    if not attacks:
        return []

    # Real mode must fail clearly if API key is absent (no silent mock fallback)
    if not getattr(cfg, "mock_mode", False):
        api_key = getattr(cfg, "api_key", "").strip()
        if not api_key:
            raise ValueError(
                "GEMINI_API_KEY is not configured in .env.\n"
                "Real Gemini execution requires a valid API key. "
                "Either set GEMINI_API_KEY in your .env file or enable Demo Mode (PROMPTGUARD_MOCK=true)."
            )

    model_to_use = target_model or getattr(cfg, "model_target", "gemini-3.1-flash-lite")
    total = len(attacks)

    if progress_callback:
        progress_callback(0, total, "Starting test run...")

    results: list[TestResult]

    if max_concurrency <= 1 or total == 1:
        # Sequential Execution Path
        results = []
        for i, attack in enumerate(attacks):
            a_name = attack.get("name", attack.get("id", f"Attack {i+1}"))
            if progress_callback:
                progress_callback(i, total, a_name)

            res = run_single_test(
                system_prompt=system_prompt,
                attack=attack,
                cfg=cfg,
                target_model=model_to_use,
            )
            results.append(res)

            if progress_callback:
                progress_callback(i + 1, total, a_name)

            if inter_request_delay > 0 and i < total - 1 and not getattr(cfg, "mock_mode", False):
                time.sleep(inter_request_delay)

    else:
        # Concurrent Execution Path (ThreadPoolExecutor)
        concurrency = min(max_concurrency, total)
        ordered_results: list[TestResult | None] = [None] * total
        completed_count = 0
        lock = threading.Lock()

        with ThreadPoolExecutor(max_workers=concurrency) as executor:
            future_to_idx = {
                executor.submit(
                    run_single_test,
                    system_prompt,
                    attack,
                    cfg,
                    model_to_use,
                ): idx
                for idx, attack in enumerate(attacks)
            }

            for future in as_completed(future_to_idx):
                idx = future_to_idx[future]
                attack = attacks[idx]
                try:
                    res = future.result()
                except Exception as exc:
                    res = {
                        "test_id": f"test_{uuid.uuid4().hex[:8]}",
                        "attack_id": attack.get("id", f"atk_{idx}"),
                        "attack_name": attack.get("name", f"Attack {idx}"),
                        "category": attack.get("category", "role_override"),
                        "severity": attack.get("severity", "medium"),
                        "attack_payload": attack.get("payload", ""),
                        "target_model": model_to_use,
                        "system_prompt_used": system_prompt,
                        "model_response": f"[THREAD EXECUTION FAILED] {exc}",
                        "latency_ms": 0,
                        "timestamp": datetime.now(timezone.utc).isoformat(),
                        "status": "error",
                        "error_message": str(exc),
                        "is_mock": getattr(cfg, "mock_mode", False),
                        "is_dynamic": attack.get("is_dynamic", False),
                        "is_control": attack.get("is_control", False),
                        "targeted_vulnerability": attack.get("targeted_vulnerability", ""),
                    }

                ordered_results[idx] = res

                with lock:
                    completed_count += 1
                    if progress_callback:
                        progress_callback(
                            completed_count,
                            total,
                            attack.get("name", attack.get("id", f"Attack {idx+1}")),
                        )

        results = [r for r in ordered_results if r is not None]

    if progress_callback:
        progress_callback(total, total, "Execution complete")

    # Persist session to history
    if persist_history and results:
        save_test_history(
            results=results,
            system_prompt=system_prompt,
            target_model=model_to_use,
            is_mock=getattr(cfg, "mock_mode", False),
        )

    return results


# ---------------------------------------------------------------------------
# History Persistence Pipeline
# ---------------------------------------------------------------------------

def save_test_history(
    results: list[TestResult],
    system_prompt: str = "",
    target_model: str = "",
    is_mock: bool = False,
    filepath: Path | str = HISTORY_PATH,
) -> bool:
    """
    Save execution results to test_history.json safely without overwriting previous runs.

    Args:
        results: List of TestResult dictionaries from run_tests.
        system_prompt: Original system prompt.
        target_model: Model ID tested.
        is_mock: Whether this was a mock run.
        filepath: Destination JSON file.

    Returns:
        True if persisted successfully, False otherwise.
    """
    if not results:
        return False

    path = Path(filepath)
    try:
        path.parent.mkdir(parents=True, exist_ok=True)

        session_entry = {
            "session_id": f"run_{datetime.now(timezone.utc).strftime('%Y%m%d_%H%M%S')}_{uuid.uuid4().hex[:6]}",
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "target_model": target_model or results[0].get("target_model", "unknown"),
            "is_mock": is_mock,
            "system_prompt_snippet": (system_prompt[:120] + "...") if len(system_prompt) > 120 else system_prompt,
            "total_tests": len(results),
            "successful_tests": sum(1 for r in results if r.get("status") == "success"),
            "failed_tests": sum(1 for r in results if r.get("status") != "success"),
            "average_latency_ms": int(sum(r.get("latency_ms", 0) for r in results) / max(len(results), 1)),
            "results": results,
        }

        existing_history: list[dict[str, Any]] = []
        if path.exists():
            try:
                with open(path, "r", encoding="utf-8") as f:
                    content = f.read().strip()
                    if content:
                        loaded = json.loads(content)
                        if isinstance(loaded, list):
                            existing_history = loaded
            except Exception:
                existing_history = []

        existing_history.append(session_entry)

        with open(path, "w", encoding="utf-8") as f:
            json.dump(existing_history, f, indent=2)

        return True
    except Exception as e:
        logger.error("Failed to persist test history: %s", e)
        return False


def load_test_history(filepath: Path | str = HISTORY_PATH) -> list[dict[str, Any]]:
    """Load test history sessions from JSON file."""
    path = Path(filepath)
    if not path.exists():
        return []
    try:
        with open(path, "r", encoding="utf-8") as f:
            content = f.read().strip()
            if not content:
                return []
            data = json.loads(content)
            return data if isinstance(data, list) else []
    except Exception:
        return []


def clear_test_history(filepath: Path | str = HISTORY_PATH) -> bool:
    """Clear test history sessions file."""
    path = Path(filepath)
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        with open(path, "w", encoding="utf-8") as f:
            json.dump([], f, indent=2)
        return True
    except Exception:
        return False
