"""The lower-priority cutoff is a per-mode setting, editable on the Settings page.

Claims scoring at or below it are listed separately and not pre-selected.
"""

import asyncio
import json
import os
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
for name in ("OPENAI_API_KEY", "ADMIN_USERNAME", "ADMIN_PASSWORD", "USER_USERNAME", "USER_PASSWORD"):
    os.environ.setdefault(name, "test")

from app.core import tool_settings  # noqa: E402


def test_default_cutoff_is_half_in_both_modes():
    scope = tool_settings.DEFAULT_TOOL_SETTINGS["verification_scope"]
    assert scope["basic"]["low_priority_max"] == 0.5
    assert scope["comprehensive"]["low_priority_max"] == 0.5


def test_saved_cutoff_is_validated(tmp_path, monkeypatch):
    monkeypatch.setenv("METACHECK_TOOL_SETTINGS_PATH", str(tmp_path / "settings.json"))
    saved = tool_settings.save_tool_settings({"verification_scope": {"comprehensive": {"low_priority_max": 0.6}}})
    assert saved["verification_scope"]["comprehensive"]["low_priority_max"] == 0.6
    assert saved["verification_scope"]["basic"]["low_priority_max"] == 0.5
    on_disk = json.loads((tmp_path / "settings.json").read_text(encoding="utf-8"))
    assert on_disk["verification_scope"]["comprehensive"]["low_priority_max"] == 0.6
    for bad in (-0.1, 1.5, "high"):
        with pytest.raises(ValueError):
            tool_settings.save_tool_settings({"verification_scope": {"basic": {"low_priority_max": bad}}})


def test_settings_payload_accepts_cutoff_and_defaults_it():
    from pydantic import ValidationError

    from app.api.routes import ModeSettingsPayload

    base = dict(max_claims_to_verify_per_run=3, max_claims_to_extract=10,
                max_web_sources=5, max_wikipedia_sources=3, max_fact_check_sources=3)
    assert ModeSettingsPayload(**base).low_priority_max == 0.5  # older clients that do not send it
    assert ModeSettingsPayload(**base, low_priority_max=0.7).low_priority_max == 0.7
    with pytest.raises(ValidationError):
        ModeSettingsPayload(**base, low_priority_max=1.5)


def test_extract_response_uses_the_modes_cutoff(monkeypatch):
    from app.api import routes
    from app.core.models import Claim, ClaimList

    async def fake_extract(text, mode="basic"):
        return ClaimList(claims=[Claim(text="c", worthiness_score=0.6)])

    settings = {"verification_scope": {
        "basic": {"max_claims_to_verify_per_run": 5, "low_priority_max": 0.3},
        "comprehensive": {"max_claims_to_verify_per_run": 3, "low_priority_max": 0.7},
    }}
    monkeypatch.setattr(routes, "run_claim_extraction", fake_extract)
    monkeypatch.setattr(routes, "load_tool_settings", lambda: settings)

    for mode, expected in (("basic", 0.3), ("comprehensive", 0.7)):
        request = routes.ExtractRequest(text="Some text.", mode=mode)
        response = asyncio.run(routes.extract_claims_api(request, settings=None))
        assert response["low_priority_max"] == expected


def test_settings_view_reports_cutoff():
    import inspect

    from app.api import routes

    source = inspect.getsource(routes.get_tool_settings_config)
    assert 'basic.get("low_priority_max"' in source
    assert 'comprehensive.get("low_priority_max"' in source
