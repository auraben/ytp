import os
from pathlib import Path
from unittest.mock import patch

import run


def test_ensure_env_file_copies_example(tmp_path: Path, monkeypatch) -> None:
    example = tmp_path / ".env.example"
    env_file = tmp_path / ".env"
    example.write_text("HOST=127.0.0.1\nPORT=8123\n", encoding="utf-8")

    monkeypatch.setattr(run, "ENV_EXAMPLE", example)
    monkeypatch.setattr(run, "ENV_FILE", env_file)

    run.ensure_env_file()

    assert env_file.read_text(encoding="utf-8") == "HOST=127.0.0.1\nPORT=8123\n"


def test_main_uses_port_from_env(monkeypatch) -> None:
    monkeypatch.setenv("HOST", "127.0.0.1")
    monkeypatch.setenv("PORT", "8123")
    monkeypatch.setenv("RELOAD", "false")

    with (
        patch.object(run, "ensure_env_file"),
        patch.object(run, "load_dotenv"),
        patch.object(run.uvicorn, "run") as mocked_run,
    ):
        run.main()

    mocked_run.assert_called_once_with(
        "app.main:app",
        host="127.0.0.1",
        port=8123,
        reload=False,
    )
    assert os.getenv("PORT") == "8123"
