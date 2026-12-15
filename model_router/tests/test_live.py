"""Opt-in live smoke test against real deployments:

    MODEL_ROUTER_LIVE=1 MODEL_ROUTER_LIVE_GPT=gpt-4o MODEL_ROUTER_LIVE_CLAUDE=claude-sonnet-4-5 \
        pytest -q model_router/tests/test_live.py

Uses model_router/router_config.json (or $MODEL_ROUTER_LIVE_CONFIG) for endpoint and key.
"""
import os
from pathlib import Path

import pytest
from pydantic import BaseModel

from model_router import ModelRouter, RouterConfig

LIVE = os.environ.get("MODEL_ROUTER_LIVE") == "1"
pytestmark = pytest.mark.skipif(not LIVE, reason="set MODEL_ROUTER_LIVE=1 to call real deployments")
CONFIG = os.environ.get("MODEL_ROUTER_LIVE_CONFIG") or str(Path(__file__).resolve().parents[1] / "router_config.json")


class Ref(BaseModel):
    """Who the note is about."""
    patient_ref: str
    has_phone: bool


@pytest.mark.parametrize("env", ["MODEL_ROUTER_LIVE_GPT", "MODEL_ROUTER_LIVE_CLAUDE"])
def test_live_structured(env):
    model = os.environ.get(env)
    if not model:
        pytest.skip(f"{env} not set")
    router = ModelRouter(RouterConfig.load(CONFIG))
    res = router.run(model, "Fill the fields from the note. Copy placeholders exactly.",
                     "Get all Medical records for Abhinav - Ph: 8105674887", response_model=Ref, max_tokens=200)
    assert res.ok, res.error
    assert res.parsed.patient_ref == "[NAME_1]" and res.parsed.has_phone
    assert res.usage.total_tokens > 0 and "Abhinav" not in str(res.redaction.sent)
