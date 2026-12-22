import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))


@pytest.fixture(autouse=True)
def _clean_env(monkeypatch, tmp_path):
    for var in ("AZURE_AI_ENDPOINT", "AZURE_AI_API_KEY", "MODEL_ROUTER_AUTH", "AZURE_TENANT_ID", "AZURE_CLIENT_ID",
                "AZURE_CLIENT_SECRET", "MODEL_ROUTER_API_KEYS", "MODEL_ROUTER_API_NO_AUTH", "INCLUSION_API_KEYS", "INCLUSION_API_MODEL",
                "INCLUSION_API_LOOKBACK_YEARS"):
        monkeypatch.delenv(var, raising=False)
    monkeypatch.setenv("MODEL_ROUTER_CONFIG", str(tmp_path / "absent.json"))
    monkeypatch.setenv("MODEL_ROUTER_ENV_FILE", str(tmp_path / "absent.env"))
