import json
import os
from pathlib import Path
from typing import Any


# Reasoning effort options; applied to the gpt-6 models.
REASONING_LEVELS = ["low", "medium", "high"]

# Claims scoring at or below this worthiness are listed as lower priority and
# not pre-selected for verification. Editable per mode on the Settings page.
DEFAULT_LOW_PRIORITY_MAX = 0.5

DEFAULT_TOOL_SETTINGS = {
    "verification_scope": {
        "basic": {
            "max_claims_to_verify_per_run": 5,
            "max_claims_to_extract": 10,
            "max_web_sources": 5,
            "max_wikipedia_sources": 3,
            "max_fact_check_sources": 3,
            "wikipedia_enabled": True,
            "low_priority_max": DEFAULT_LOW_PRIORITY_MAX,
        },
        "comprehensive": {
            "max_claims_to_verify_per_run": 5,
            "max_claims_to_extract": 10,
            "max_web_sources": 5,
            "max_wikipedia_sources": 3,
            "max_fact_check_sources": 3,
            "wikipedia_enabled": True,
            "low_priority_max": DEFAULT_LOW_PRIORITY_MAX,
        },
    },
    "performance_cost_controls": {
        "model_choice": "gpt-6-luna",
        "reasoning_level": "medium",
        "allowed_models": ["gpt-6-luna", "gpt-6.1-terra", "gpt-6.2-sol"],
        "per_claim_timeout_seconds": 90,
        "tavily_search_depth": "basic",
        # Model-led evidence judgment with provenance checks; legacy methods
        # remain available for reproducing earlier runs.
        "verdict_method": "model_guided",
    },
}

VERDICT_METHODS = ("model_guided", "model_checked", "rule")
DEFAULT_VERDICT_METHOD = "model_guided"

# Most results asked from each evidence source per claim (Settings page range)
MAX_SOURCE_RESULTS = 10


def _merge_dict(base: dict[str, Any], override: dict[str, Any]) -> dict[str, Any]:
    merged = dict(base)
    for key, value in override.items():
        if isinstance(value, dict) and isinstance(base.get(key), dict):
            merged[key] = _merge_dict(base[key], value)
        else:
            merged[key] = value
    return merged


def get_tool_settings_path() -> Path:
    env_path = os.getenv("METACHECK_TOOL_SETTINGS_PATH")
    if env_path:
        return Path(env_path)
    return Path(__file__).resolve().parents[1] / "config" / "settings.json"


def load_tool_settings() -> dict[str, Any]:
    path = get_tool_settings_path()
    try:
        with path.open("r", encoding="utf-8") as f:
            user_settings = json.load(f)
            if isinstance(user_settings, dict):
                # Ignore retired controls in older settings files; they cannot
                # re-enable additional model or search passes.
                perf = user_settings.get("performance_cost_controls")
                if isinstance(perf, dict):
                    for key in ("verdict_recheck_enabled", "targeted_search_enabled"):
                        perf.pop(key, None)
                return _merge_dict(DEFAULT_TOOL_SETTINGS, user_settings)
    except FileNotFoundError:
        pass
    except Exception as exc:
        print(f"Warning: failed to load tool settings from {path}: {exc}")
    return DEFAULT_TOOL_SETTINGS


def _validate_tool_settings(settings: dict[str, Any]) -> dict[str, Any]:
    verification_scope = settings.get("verification_scope", {})
    basic = verification_scope.get("basic", {})
    comprehensive = verification_scope.get("comprehensive", {})
    perf = settings.get("performance_cost_controls", {})

    def _as_int(value: Any, key: str) -> int:
        try:
            return int(value)
        except Exception as exc:
            raise ValueError(f"{key} must be an integer") from exc

    basic_verify = _as_int(basic.get("max_claims_to_verify_per_run"), "basic.max_claims_to_verify_per_run")
    comp_verify = _as_int(
        comprehensive.get("max_claims_to_verify_per_run"),
        "comprehensive.max_claims_to_verify_per_run",
    )
    basic_extract = _as_int(basic.get("max_claims_to_extract"), "basic.max_claims_to_extract")
    comp_extract = _as_int(
        comprehensive.get("max_claims_to_extract"),
        "comprehensive.max_claims_to_extract",
    )

    # Source limits
    basic_web = _as_int(basic.get("max_web_sources"), "basic.max_web_sources")
    basic_wiki = _as_int(basic.get("max_wikipedia_sources"), "basic.max_wikipedia_sources")
    basic_fact = _as_int(basic.get("max_fact_check_sources"), "basic.max_fact_check_sources")
    comp_web = _as_int(comprehensive.get("max_web_sources"), "comprehensive.max_web_sources")
    comp_wiki = _as_int(comprehensive.get("max_wikipedia_sources"), "comprehensive.max_wikipedia_sources")
    comp_fact = _as_int(comprehensive.get("max_fact_check_sources"), "comprehensive.max_fact_check_sources")

    if not 1 <= basic_verify <= 5:
        raise ValueError("basic.max_claims_to_verify_per_run must be between 1 and 5")
    if not 1 <= comp_verify <= 5:
        raise ValueError("comprehensive.max_claims_to_verify_per_run must be between 1 and 5")
    if not 1 <= basic_extract <= 10:
        raise ValueError("basic.max_claims_to_extract must be between 1 and 10")
    if not 1 <= comp_extract <= 10:
        raise ValueError("comprehensive.max_claims_to_extract must be between 1 and 10")

    def _as_cutoff(value: Any, key: str) -> float:
        try:
            cutoff = float(value)
        except Exception as exc:
            raise ValueError(f"{key} must be a number") from exc
        if not 0.0 <= cutoff <= 1.0:
            raise ValueError(f"{key} must be between 0.0 and 1.0")
        return cutoff

    basic_low = _as_cutoff(basic.get("low_priority_max"), "basic.low_priority_max")
    comp_low = _as_cutoff(comprehensive.get("low_priority_max"), "comprehensive.low_priority_max")

    # Validate source limits (1 to MAX_SOURCE_RESULTS for each)
    for key, value in (("basic.max_web_sources", basic_web), ("basic.max_wikipedia_sources", basic_wiki),
                       ("basic.max_fact_check_sources", basic_fact),
                       ("comprehensive.max_web_sources", comp_web),
                       ("comprehensive.max_wikipedia_sources", comp_wiki),
                       ("comprehensive.max_fact_check_sources", comp_fact)):
        if not 1 <= value <= MAX_SOURCE_RESULTS:
            raise ValueError(f"{key} must be between 1 and {MAX_SOURCE_RESULTS}")

    def _as_bool(value: Any, key: str) -> bool:
        if not isinstance(value, bool):
            raise ValueError(f"{key} must be true or false")
        return value

    basic_wiki_on = _as_bool(basic.get("wikipedia_enabled", True), "basic.wikipedia_enabled")
    comp_wiki_on = _as_bool(comprehensive.get("wikipedia_enabled", True), "comprehensive.wikipedia_enabled")

    allowed_models = perf.get("allowed_models", DEFAULT_TOOL_SETTINGS["performance_cost_controls"]["allowed_models"])
    if not isinstance(allowed_models, list) or not allowed_models:
        raise ValueError("performance_cost_controls.allowed_models must be a non-empty list")
    model_choice = perf.get("model_choice")
    if model_choice not in allowed_models:
        raise ValueError("performance_cost_controls.model_choice must be one of allowed_models")

    reasoning_level = perf.get("reasoning_level", "medium")
    if reasoning_level not in REASONING_LEVELS:
        raise ValueError("performance_cost_controls.reasoning_level must be 'low', 'medium' or 'high'")

    try:
        per_claim_timeout = float(perf.get("per_claim_timeout_seconds"))
    except Exception as exc:
        raise ValueError("performance_cost_controls.per_claim_timeout_seconds must be numeric") from exc
    if per_claim_timeout <= 0:
        raise ValueError("performance_cost_controls.per_claim_timeout_seconds must be > 0")

    tavily_search_depth = perf.get("tavily_search_depth", "basic")
    if tavily_search_depth not in ["basic", "advanced"]:
        raise ValueError("performance_cost_controls.tavily_search_depth must be 'basic' or 'advanced'")

    verdict_method = perf.get("verdict_method", DEFAULT_VERDICT_METHOD)
    if verdict_method not in VERDICT_METHODS:
        raise ValueError("performance_cost_controls.verdict_method must be one of " + ", ".join(VERDICT_METHODS))

    return {
        "verification_scope": {
            "basic": {
                "max_claims_to_verify_per_run": basic_verify,
                "max_claims_to_extract": basic_extract,
                "max_web_sources": basic_web,
                "max_wikipedia_sources": basic_wiki,
                "max_fact_check_sources": basic_fact,
                "wikipedia_enabled": basic_wiki_on,
                "low_priority_max": basic_low,
            },
            "comprehensive": {
                "max_claims_to_verify_per_run": comp_verify,
                "max_claims_to_extract": comp_extract,
                "max_web_sources": comp_web,
                "max_wikipedia_sources": comp_wiki,
                "max_fact_check_sources": comp_fact,
                "wikipedia_enabled": comp_wiki_on,
                "low_priority_max": comp_low,
            },
        },
        "performance_cost_controls": {
            "model_choice": model_choice,
            "reasoning_level": reasoning_level,
            "allowed_models": allowed_models,
            "per_claim_timeout_seconds": per_claim_timeout,
            "tavily_search_depth": tavily_search_depth,
            "verdict_method": verdict_method,
        },
    }


def save_tool_settings(partial_settings: dict[str, Any]) -> dict[str, Any]:
    merged = _merge_dict(DEFAULT_TOOL_SETTINGS, partial_settings or {})
    # A save that does not send the verdict method keeps the saved one
    if "verdict_method" not in (partial_settings or {}).get("performance_cost_controls", {}):
        saved = load_tool_settings().get("performance_cost_controls", {}).get(
            "verdict_method", DEFAULT_VERDICT_METHOD)
        merged["performance_cost_controls"] = {**merged["performance_cost_controls"], "verdict_method": saved}
    validated = _validate_tool_settings(merged)

    path = get_tool_settings_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8") as f:
        json.dump(validated, f, indent=2)
        f.write("\n")
    return validated
