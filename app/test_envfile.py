"""The optional app/.env file that holds the Claude API key."""
import os
from pathlib import Path

import envfile


def test_loads_the_key_when_it_is_not_set(tmp_path, monkeypatch):
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    path = tmp_path / ".env"
    path.write_text('ANTHROPIC_API_KEY="sk-ant-test-123"\n', encoding="utf-8")
    assert envfile.load(path) is True
    assert os.environ["ANTHROPIC_API_KEY"] == "sk-ant-test-123"


def test_a_key_already_set_in_windows_wins(tmp_path, monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "from-windows")
    path = tmp_path / ".env"
    path.write_text("ANTHROPIC_API_KEY=from-file\n", encoding="utf-8")
    envfile.load(path)
    assert os.environ["ANTHROPIC_API_KEY"] == "from-windows"


def test_no_file_is_fine(tmp_path, monkeypatch):
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    assert envfile.load(tmp_path / "missing.env") is False
    assert "ANTHROPIC_API_KEY" not in os.environ


def test_comments_and_a_byte_order_mark_are_handled(tmp_path, monkeypatch):
    """Notepad may save with a BOM; the key must still be read."""
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    path = tmp_path / ".env"
    path.write_text("ANTHROPIC_API_KEY=sk-ant-bom\n# my Claude key\n", encoding="utf-8-sig")
    envfile.load(path)
    assert os.environ["ANTHROPIC_API_KEY"] == "sk-ant-bom"


def test_default_file_sits_next_to_the_code_and_git_ignores_it():
    assert envfile.ENV_FILE == Path(envfile.__file__).with_name(".env")
    ignored = Path(envfile.__file__).with_name(".gitignore").read_text(encoding="utf-8").split()
    assert ".env" in ignored


def test_the_example_file_holds_no_real_key():
    example = Path(envfile.__file__).with_name(".env.example").read_text(encoding="utf-8")
    assert "ANTHROPIC_API_KEY=" in example and "sk-ant-api" not in example
