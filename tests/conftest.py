"""Shared pytest configuration for the agent test suite."""

import pathlib

import pytest

_INTEGRATION_DIRECTORY = pathlib.Path(__file__).parent / "integration"


def pytest_collection_modifyitems(items: list[pytest.Item]) -> None:
    """Marks every test under tests/integration as an integration test.

    Live API tests can then be selected with `-m integration` or left out with
    `-m "not integration"` without each module marking itself.

    Args:
        items: The collected test items, modified in place.
    """
    for item in items:
        if item.path.is_relative_to(_INTEGRATION_DIRECTORY):
            item.add_marker(pytest.mark.integration)
