"""Errors that runs, sessions and workflows raise.

Every error of the package is an `AgentError`, so one `except` clause catches
them all. Invalid arguments still raise the built-in `ValueError` and
`TypeError`, and errors from genai, pydantic and tools propagate unchanged.
"""


class AgentError(Exception):
    """The base of the errors that this package raises."""


class SessionConflictError(AgentError):
    """A session changed after a run read it, so the run did not write to it.

    A run reads its session's history with the history's revision, and
    writes only if the session is still at that revision when the run ends.

    Attributes:
        expected_revision: The revision that the run read.
        actual_revision: The session's revision when the run went to write.
    """

    def __init__(self, expected_revision: int, actual_revision: int):
        super().__init__(expected_revision, actual_revision)
        self.expected_revision = expected_revision
        self.actual_revision = actual_revision

    def __str__(self) -> str:
        return (
            f"The session changed during the run: the run read revision"
            f" {self.expected_revision}, and the session is now at revision"
            f" {self.actual_revision}. Read the session again and retry."
        )


class MaxDepthExceededError(AgentError):
    """An agent tool would nest runs deeper than the runner allows.

    Agents that call each other as tools in a cycle end with this error.
    """


class WorkflowError(AgentError):
    """A workflow is malformed, or a step left it with nowhere to go."""


class StepLimitExceededError(WorkflowError):
    """A workflow made as many steps as its limit without reaching its end."""
