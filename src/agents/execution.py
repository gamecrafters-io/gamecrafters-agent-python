from dataclasses import dataclass
from .agents import Agent, AgentState
from .messages import BaseMessage

@dataclass
class RunResult:
    """Represents the result of a single agent run"""
    state: AgentState

    @property
    def final_output(self) -> BaseMessage | None:
        """The last message produced by the agent, or None if the run produced nothing"""
        if not self.state.messages:
            return None

        return self.state.messages[-1]

class Runner:
    @staticmethod
    async def run(agent: Agent, input: str, session_id: str | None = None) -> RunResult:
        """
        Run an agent on an input

        Args:
            agent: The agent to run
            input: The user's input to process
            session_id: Optional session to run in (uses the default if None)

        Returns:
            The result of the run
        """

        return RunResult(state=await agent.invoke(input, session_id))
