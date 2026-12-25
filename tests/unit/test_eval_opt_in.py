"""The evals use the real AI model, so they must never run unless asked for.

Each case runs pytest inside pytest, with our hooks, on three tiny tests.
"""

import pytest

pytest_plugins = ["pytester"]

TESTS = """
import pytest

def test_unit():
    pass

@pytest.mark.integration
def test_integration():
    pass

@pytest.mark.eval
def test_eval():
    pass
"""


@pytest.mark.parametrize(
    ("args", "ran"),
    [
        ([], {"test_unit", "test_integration"}),
        # Once ran the evals with the real model: this -m replaced "-m not eval".
        (["-m", "not integration"], {"test_unit"}),
        (["-m", "integration"], {"test_integration"}),
        # Asking by marker is not enough: only --evals runs them.
        (["-m", "eval"], set()),
        (["--evals"], {"test_eval"}),
        (["--evals", "-m", "not integration"], {"test_eval"}),
    ],
)
def test_evals_run_only_with_their_option(
    pytester: pytest.Pytester, args: list[str], ran: set[str]
) -> None:
    pytester.makeconftest(
        "from tests.conftest import pytest_addoption, pytest_collection_modifyitems  # noqa: F401"
    )
    pytester.makeini(
        "[pytest]\nmarkers =\n    integration: x\n    eval: x\naddopts = --strict-markers\n"
    )
    pytester.makepyfile(TESTS)

    passed, _, _ = pytester.inline_run(*args).listoutcomes()

    assert {report.nodeid.split("::")[-1] for report in passed} == ran
