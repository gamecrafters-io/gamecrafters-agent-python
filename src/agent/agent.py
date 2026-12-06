import json
from pydantic import BaseModel
from typing import Any
from .anthropic.llm import LLM as AnthropicLLM
from .deepseek.llm import LLM as DeepSeekLLM
from .google.llm import LLM as GoogleLLM
from .llm import LLM
from .memory import DEFAULT_SESSION, ShortTermMemory
from .messages import AssistantMessage, SystemMessage, ToolMessage, UserMessage
from .openai.llm import LLM as OpenAILLM
from .state_machine import EntryPoint, StateMachine, StateMachineError, Step, Termination
from .tooling import Tool
from .usages import TokenUsage

# Map of the supported providers to their LLM implementation
PROVIDERS: dict[str, type[LLM]] = {
    "openai": OpenAILLM,
    "anthropic": AnthropicLLM,
    "deepseek": DeepSeekLLM,
    "google": GoogleLLM,
}

def parse_model(model: str) -> tuple[str, str]:
    """
    Split a prefixed model identifier into its provider and model name

    Args:
        model: Name/identifier of the model, in "<provider>/<model>" form

    Returns:
        The provider name and the model name to send to that provider
    """

    provider, separator, name = model.partition("/")

    if not separator or not name:
        raise ValueError(f"Invalid model {model}. Expected '<provider>/<model>'.")

    if provider not in PROVIDERS:
        raise ValueError(f"Invalid provider {provider}.")

    return provider, name

# Define the state model
class AgentState(BaseModel):
    input: str  # The current input being processed
    instructions: str | None = None  # System instructions for the agent
    messages: list[Any] = []  # List of conversation messages
    current_tool_calls: list[Any] | None = None  # Current pending tool calls
    iteration: int = 0  # Number of LLM iterations completed
    usage: TokenUsage = TokenUsage()  # Tokens used across every iteration so far

class Agent:
    def __init__(
        self,
        name: str,
        model: str,
        instructions: str,
        tools: list[Tool] | None = None,
        temperature: float = 0.7,
        max_iterations: int = 10,
        max_tokens: int | None = None,
        base_url: str | None = None,
        api_key: str | None = None,
    ):
        """
        Initialize an Agent instance

        Args:
            name: Name/identifier of the agent
            model: Name/identifier of the LLM model to use, as "<provider>/<model>"
            instructions: System instructions for the agent
            tools: Optional list of tools available to the agent
            temperature: Temperature parameter for LLM (default: 0.7)
            max_iterations: Maximum number of LLM iterations before terminating (default: 10)
            max_tokens: Optional maximum number of tokens the LLM may produce
            base_url: Optional base URL for the LLM client
            api_key: Optional API key for the LLM client
        """
        self.name = name
        self.instructions = instructions
        self.tools = tools if tools else []
        self.provider, self.model = parse_model(model)
        self.temperature = temperature
        self.max_iterations = max_iterations
        self.max_tokens = max_tokens
        self.base_url = base_url
        self.api_key = api_key
        self.memory = ShortTermMemory()

        # Initialize state machine
        self.workflow = self._create_state_machine()

    def _prepare_messages_step(self, state: AgentState) -> dict:
        """Step logic: Prepare messages for LLM consumption"""

        # Only open with the instructions when there is no history to continue
        messages = state.messages or [SystemMessage(content=state.instructions)]

        return {
            "messages": messages + [UserMessage(content=state.input)]
        }

    async def _llm_step(self, state: AgentState) -> dict:
        """Step logic: Process the current state through the LLM"""

        # Initialize the LLM of the configured provider
        llm = PROVIDERS[self.provider](
            model=self.model,
            temperature=self.temperature,
            tools=self.tools,
            max_tokens=self.max_tokens,
            base_url=self.base_url,
            api_key=self.api_key,
        )

        response = await llm.invoke(state.messages)
        tool_calls = response.tool_calls if response.tool_calls else None

        # Create assistant message with content, tool calls and the usage the call reported,
        # keeping the reasoning that DeepSeek's thinking mode wants back on later calls and
        # the steps that Gemini's stateless history has to replay as they were received
        assistant_message = AssistantMessage(
            content=response.content,
            reasoning_content=response.reasoning_content,
            steps=response.steps,
            tool_calls=tool_calls,
            usage=response.usage,
        )

        # A run loops back through the LLM after every tool call, so usage accumulates
        usage = response.usage or TokenUsage()

        return {
            "messages": state.messages + [assistant_message],
            "current_tool_calls": tool_calls,
            "iteration": state.iteration + 1,
            "usage": TokenUsage(
                input_tokens=state.usage.input_tokens + usage.input_tokens,
                cached_tokens=state.usage.cached_tokens + usage.cached_tokens,
                output_tokens=state.usage.output_tokens + usage.output_tokens,
                total_tokens=state.usage.total_tokens + usage.total_tokens,
            ),
        }

    def _tool_step(self, state: AgentState) -> dict:
        """Step logic: Execute any pending tool calls"""
        tool_messages = []

        for call in state.current_tool_calls or []:
            # Find the matching tool
            tool = next((t for t in self.tools if t.name == call.function_name), None)
            if tool:
                result = str(tool(**call.args))
                tool_messages.append(
                    ToolMessage(
                        content=json.dumps(result),
                        tool_call_id=call.tool_call_id,
                        name=call.function_name,
                    )
                )

        # Clear tool calls and add results to messages
        return {
            "messages": state.messages + tool_messages,
            "current_tool_calls": None
        }

    def _create_state_machine(self) -> StateMachine[AgentState]:
        """Create the internal state machine for the agent"""
        machine = StateMachine[AgentState](AgentState)

        # Create steps
        entry = EntryPoint[AgentState]()
        prepare_messages = Step[AgentState]("prepare_messages", self._prepare_messages_step)
        invoke_llm = Step[AgentState]("invoke_llm", self._llm_step)
        execute_tools = Step[AgentState]("execute_tools", self._tool_step)
        terminate = Termination[AgentState]()

        machine.add_steps([entry, prepare_messages, invoke_llm, execute_tools, terminate])

        # Add transitions
        machine.connect(entry, prepare_messages)
        machine.connect(prepare_messages, invoke_llm)

        def check_tool_calls(state: AgentState) -> Step[AgentState] | str:
            """Transition logic: Keep going while the LLM calls tools and the iteration budget holds"""
            if state.current_tool_calls and state.iteration < self.max_iterations:
                return execute_tools

            return terminate

        machine.connect(invoke_llm, [execute_tools, terminate], check_tool_calls)
        machine.connect(execute_tools, invoke_llm)  # Go back to the LLM after tool execution

        return machine

    async def invoke(self, input: str, session_id: str | None = None) -> AgentState:
        """
        Run the agent on an input

        Args:
            input: The user's input to process
            session_id: Optional session to run in (uses the default if None)

        Returns:
            The final state after processing
        """

        session_id = session_id or DEFAULT_SESSION
        self.memory.create_session(session_id)

        # Carry on from the messages the previous run in this session ended with
        previous = self.memory.get_last_object(session_id)

        run = await self.workflow.run(AgentState(
            input=input,
            instructions=self.instructions,
            messages=previous.messages if previous else [],
        ))

        state = run.get_final_state()

        if state is None:
            raise StateMachineError("Workflow finished without producing a state")

        self.memory.push(state, session_id)

        return state

    def get_session_states(self, session_id: str | None = None) -> list[AgentState]:
        """
        Get the final state of every run in a session

        Args:
            session_id: Optional session to read (uses the default if None)

        Returns:
            The states in the session, oldest first
        """

        return self.memory.get_all_objects(session_id)

    def reset_session(self, session_id: str | None = None) -> None:
        """
        Forget the history of a session, or of every session at once

        Args:
            session_id: Optional session to reset (resets all sessions if None)
        """

        self.memory.reset(session_id)
