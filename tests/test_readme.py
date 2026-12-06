"""The README's reproduction commands point at things that exist (ROADMAP P11.1).

The README is the reproducibility entry point, so a renamed config, module, script or report
must fail here rather than leave a command that no longer runs.
"""

from __future__ import annotations

import importlib.util
import re
from pathlib import Path

import pytest

from finqa.cli import build_parser

ROOT = Path(__file__).resolve().parents[1]
README = (ROOT / "README.md").read_text(encoding="utf-8")


def _found(pattern: str) -> list[str]:
    return sorted(set(re.findall(pattern, README)))


def test_readme_names_commands() -> None:
    for needle in ("finqa draft", "finqa verify", "finqa report", "streamlit run"):
        assert needle in README


@pytest.mark.parametrize("path", _found(r"\bconfigs/[\w/.-]+\.yaml"))
def test_config_paths_exist(path: str) -> None:
    assert (ROOT / path).is_file()


@pytest.mark.parametrize(
    "path", _found(r"\b(?:scripts|app|data|docs)/[\w/.-]+\.(?:py|sh|sbatch|json|md|csv|yaml)")
)
def test_file_paths_exist(path: str) -> None:
    assert (ROOT / path).is_file()


@pytest.mark.parametrize("module", _found(r"python -m (finqa(?:\.\w+)+)"))
def test_modules_exist(module: str) -> None:
    assert importlib.util.find_spec(module) is not None


@pytest.mark.parametrize("milestone", _found(r"--milestone (\w+)"))
def test_milestones_are_cli_choices(milestone: str) -> None:
    build_parser().parse_args(["report", "--milestone", milestone])


@pytest.mark.parametrize("link", _found(r"\]\(((?!https?://|#)[^)#]+)"))
def test_relative_links_exist(link: str) -> None:
    assert (ROOT / link).exists()


def test_env_example_lists_every_secret() -> None:
    from finqa.config import Secrets

    example = (ROOT / ".env.example").read_text(encoding="utf-8")
    for name in Secrets.model_fields:
        assert f"{name.upper()}=" in example
        assert f"`{name.upper()}`" in README
