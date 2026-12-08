"""Model choices on the Settings page: the gpt-6 family only, gpt-6-luna by default."""

import json
import os
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
for name in ("OPENAI_API_KEY", "ADMIN_USERNAME", "ADMIN_PASSWORD", "USER_USERNAME", "USER_PASSWORD"):
    os.environ.setdefault(name, "test")

from app.core import tool_settings  # noqa: E402

MODELS = ["gpt-6-luna", "gpt-6.1-terra", "gpt-6.2-sol"]


def test_default_models():
    perf = tool_settings.DEFAULT_TOOL_SETTINGS["performance_cost_controls"]
    assert perf["allowed_models"] == MODELS
    assert perf["model_choice"] == "gpt-6-luna"


def test_settings_file_lists_the_same_models():
    path = Path(__file__).resolve().parents[1] / "app" / "config" / "settings.json"
    perf = json.loads(path.read_text(encoding="utf-8"))["performance_cost_controls"]
    assert perf["allowed_models"] == MODELS
    assert perf["model_choice"] in MODELS


def test_old_models_are_rejected(tmp_path, monkeypatch):
    monkeypatch.setenv("METACHECK_TOOL_SETTINGS_PATH", str(tmp_path / "settings.json"))
    for model in ("gpt-5.1", "gpt-4.1-mini", "gpt-5-mini"):
        with pytest.raises(ValueError):
            tool_settings.save_tool_settings({"performance_cost_controls": {"model_choice": model}})
    saved = tool_settings.save_tool_settings({"performance_cost_controls": {"model_choice": "gpt-6.2-sol"}})
    assert saved["performance_cost_controls"]["model_choice"] == "gpt-6.2-sol"


def test_reasoning_level_applies_to_every_gpt6_model():
    from app.core.constants import reasoning_effort_for

    for model in MODELS:
        assert reasoning_effort_for(model, "high") == "high"
    assert reasoning_effort_for("gpt-4.1-mini", "high") is None
