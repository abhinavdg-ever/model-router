import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))   # the folder that holds model_router/

from model_router.common.config import RedactionConfig  # noqa: E402
from model_router.redaction import Redactor  # noqa: E402


@pytest.fixture(autouse=True)
def _clean_env(monkeypatch, tmp_path):
    for var in ("AZURE_AI_ENDPOINT", "AZURE_AI_API_KEY", "MODEL_ROUTER_AUTH", "AZURE_TENANT_ID", "AZURE_CLIENT_ID",
                "AZURE_CLIENT_SECRET"):
        monkeypatch.delenv(var, raising=False)
    monkeypatch.setenv("MODEL_ROUTER_CONFIG", str(tmp_path / "absent.json"))   # never read the real key
    monkeypatch.setenv("MODEL_ROUTER_ENV_FILE", str(tmp_path / "absent.env"))


@pytest.fixture(scope="session")
def redactor():
    r = Redactor(RedactionConfig())
    r.preload()
    return r


def redact(redactor, text, phi=None):
    return redactor.session(phi).redact(text)
