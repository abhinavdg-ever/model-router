import os

from model_router.common.envfile import load_env_file


def test_reads_values_and_keeps_existing(tmp_path, monkeypatch):
    env = tmp_path / ".env"
    env.write_text("# comment\n"
                   "MR_A=plain\n"
                   "export MR_B = 'quoted # not a comment'\n"
                   'MR_C="double"\n'
                   "MR_D=value # trailing comment\n"
                   "MR_E=\n"
                   "MR_KEEP=from-file\n"
                   "not a line\n")
    monkeypatch.setenv("MR_KEEP", "from-shell")
    monkeypatch.setenv("MODEL_ROUTER_ENV_FILE", str(env))
    for k in "ABCDE":
        monkeypatch.delenv(f"MR_{k}", raising=False)
    assert load_env_file() == env
    assert [os.environ[f"MR_{k}"] for k in "ABCDE"] == ["plain", "quoted # not a comment", "double", "value", ""]
    assert os.environ["MR_KEEP"] == "from-shell"


def test_missing_file_is_fine(tmp_path, monkeypatch):
    monkeypatch.setenv("MODEL_ROUTER_ENV_FILE", str(tmp_path / "nope.env"))
    assert load_env_file() is None


def test_windows_notepad_file(tmp_path, monkeypatch):
    env = tmp_path / ".env"
    env.write_bytes("\ufeffMR_BOM=one\r\nMR_CRLF=two\r\n".encode("utf-8"))
    monkeypatch.setenv("MODEL_ROUTER_ENV_FILE", str(env))
    monkeypatch.delenv("MR_BOM", raising=False)
    monkeypatch.delenv("MR_CRLF", raising=False)
    load_env_file()
    assert os.environ["MR_BOM"] == "one" and os.environ["MR_CRLF"] == "two"
