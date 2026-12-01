from pathlib import Path

import pytest


@pytest.fixture(autouse=True)
def archive_in_tmp(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Report writes archive replaced files under a temporary folder, never the repo's runs/."""
    from finqa.eval import outputs

    root = tmp_path / "_archive"
    monkeypatch.setattr(outputs, "ARCHIVE_ROOT", root)
    monkeypatch.setattr(outputs, "_STAMP", None)
    return root


@pytest.fixture(autouse=True)
def no_tracing_in_unit_tests(
    request: pytest.FixtureRequest, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Unit tests never reach Langfuse, even if a developer's .env has keys.

    Environment variables take precedence over .env, and empty keys turn tracing off.
    """
    if "integration" not in request.keywords:
        monkeypatch.setenv("LANGFUSE_PUBLIC_KEY", "")
        monkeypatch.setenv("LANGFUSE_SECRET_KEY", "")
