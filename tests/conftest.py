"""Fixtures for every test."""

import os
from collections.abc import Iterator

import pytest

# The AI model settings of whoever runs the tests: a real key or another model
# must never change a test, nor be used by one.
_LLM_VARIABLES = [
    name
    for name in os.environ
    if name.upper().startswith(("LLM_", "OLLAMA_", "AGENT_")) or name.upper() == "GOOGLE_API_KEY"
]


def pytest_addoption(parser: pytest.Parser) -> None:
    parser.addoption(
        "--evals",
        action="store_true",
        help="Run only the agent evals, with the real AI model (tests/evals)",
    )


def pytest_collection_modifyitems(config: pytest.Config, items: list[pytest.Item]) -> None:
    """The evals run only with --evals, and then alone.

    Not left to a -m expression: pytest keeps only the last -m it is given, so
    `-m "not integration"` once dropped an `-m "not eval"` in addopts and ran
    every eval with the real model.
    """
    evals = config.getoption("--evals")
    keep = [item for item in items if (item.get_closest_marker("eval") is not None) == evals]
    if len(keep) < len(items):
        config.hook.pytest_deselected(items=[item for item in items if item not in keep])
        items[:] = keep


@pytest.fixture(autouse=True)
def _no_real_ai_model(
    request: pytest.FixtureRequest, monkeypatch: pytest.MonkeyPatch
) -> Iterator[None]:
    # The evals are the only tests meant to use the real model, and they run
    # only with --evals (see pytest_collection_modifyitems).
    if request.node.get_closest_marker("eval") is not None:
        yield
        return
    for name in _LLM_VARIABLES:
        monkeypatch.delenv(name)
    # Environment variables win over the .env file, which may hold a real key:
    # with these, any Settings() built during a test cannot create a real model.
    monkeypatch.setenv("LLM_PROVIDER", "google_genai")
    monkeypatch.setenv("GOOGLE_API_KEY", "")
    yield


@pytest.fixture(autouse=True)
def _no_real_aws_identity(monkeypatch: pytest.MonkeyPatch) -> None:
    """Tests sign with made-up AWS credentials, never with the login of whoever
    runs them, and connect with a password unless a test asks for tokens."""
    for name in os.environ:
        if name.upper().startswith("AWS_"):
            monkeypatch.delenv(name)
    monkeypatch.setenv("AWS_ACCESS_KEY_ID", "testing")
    monkeypatch.setenv("AWS_SECRET_ACCESS_KEY", "testing")
    # No profile, login or SSO cache from the home directory.
    monkeypatch.setenv("AWS_CONFIG_FILE", os.devnull)
    monkeypatch.setenv("AWS_SHARED_CREDENTIALS_FILE", os.devnull)
    monkeypatch.setenv("DATABASE_IAM_AUTH", "false")
