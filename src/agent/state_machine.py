import copy
import inspect
import uuid
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from datetime import datetime
from pydantic import BaseModel
from typing import Any, cast

# Step ids reserved for the two steps that bound every workflow
ENTRY_POINT_ID = "__entry__"
TERMINATION_ID = "__termination__"

# Format used whenever a timestamp is rendered for display
TIMESTAMP_FORMAT = "%Y-%m-%d %H:%M:%S.%f"

class StateMachineError(Exception):
    """Raised when a workflow is malformed or cannot make progress"""

class Step[StateModel: BaseModel]:
    """A single unit of work in a workflow"""

    def __init__(self, step_id: str, logic: Callable[[StateModel], dict | Awaitable[dict]]):
        """
        Initialize a Step instance

        Args:
            step_id: Unique identifier for the step
            logic: Callable, sync or async, mapping a state to the fields it updates
        """
        self.step_id = step_id
        self.logic = logic

    def __str__(self) -> str:
        return f"Step('{self.step_id}')"

    def __repr__(self) -> str:
        return self.__str__()

    async def run(self, state: StateModel, state_model: type[StateModel]) -> StateModel:
        """
        Run the step logic over a state

        Args:
            state: The state to feed to the step logic
            state_model: The model the resulting state must conform to

        Returns:
            A new state carrying the updates the logic returned
        """

        result = self.logic(state)

        if inspect.isawaitable(result):
            result = await result

        # Keep only the fields the model declares, so a step cannot widen the state
        expected_fields = state_model.model_fields

        updates = {
            name: value
            for name, value in result.items()
            if name in expected_fields
        }

        return cast(StateModel, state.model_copy(update=updates))

class EntryPoint[StateModel: BaseModel](Step[StateModel]):
    """Special step marking the start of a workflow, connected to the first business logic step"""

    def __init__(self):
        super().__init__(ENTRY_POINT_ID, lambda state: {})

class Termination[StateModel: BaseModel](Step[StateModel]):
    """Special step marking the end of a workflow, connected to the final business logic step(s)"""

    def __init__(self):
        super().__init__(TERMINATION_ID, lambda state: {})

@dataclass
class Transition[StateModel: BaseModel]:
    """An edge from one step to the steps that may follow it"""
    source: str
    targets: list[str]
    condition: Callable[[StateModel], str | list[str] | Step[StateModel] | list[Step[StateModel]]] | None = None

    def __str__(self) -> str:
        return f"Transition('{self.source}' -> {self.targets})"

    def __repr__(self) -> str:
        return self.__str__()

    def resolve(self, state: StateModel) -> list[str]:
        """
        Decide which steps this transition leads to for a state

        Args:
            state: The state to evaluate the condition against

        Returns:
            The ids of the steps to run next
        """

        if not self.condition:
            return self.targets

        result = self.condition(state)

        if isinstance(result, Step):
            return [result.step_id]

        if isinstance(result, list) and all(isinstance(target, Step) for target in result):
            return [target.step_id for target in cast(list[Step[StateModel]], result)]

        if isinstance(result, str):
            return [result]

        return cast(list[str], result)

@dataclass
class Snapshot[StateModel: BaseModel]:
    """Represents a single state snapshot in time"""
    snapshot_id: str
    timestamp: datetime
    state_data: StateModel
    state_model: type[StateModel]
    step_id: str

    def __str__(self) -> str:
        return f"Snapshot('{self.snapshot_id}') @ [{self.timestamp.strftime(TIMESTAMP_FORMAT)}]: {self.step_id}.State({self.state_data})"

    def __repr__(self) -> str:
        return self.__str__()

    @classmethod
    def create(cls, state_data: StateModel, state_model: type[StateModel], step_id: str) -> Snapshot[StateModel]:
        """
        Record the state a step left behind

        Args:
            state_data: The state to capture
            state_model: The model the state conforms to
            step_id: The step that produced the state

        Returns:
            A snapshot stamped with a fresh id and the current time
        """

        return cls(
            snapshot_id=str(uuid.uuid4()),
            timestamp=datetime.now(),
            state_data=state_data,
            state_model=state_model,
            step_id=step_id,
        )

@dataclass
class Run[StateModel: BaseModel]:
    """Represents a single execution run of the state machine"""
    run_id: str
    start_timestamp: datetime
    snapshots: list[Snapshot[StateModel]] = field(default_factory=list)
    end_timestamp: datetime | None = None

    def __str__(self) -> str:
        return f"Run('{self.run_id}')"

    def __repr__(self) -> str:
        return self.__str__()

    @classmethod
    def create(cls) -> Run[StateModel]:
        """Start a new run, stamped with a fresh id and the current time"""
        return cls(
            run_id=str(uuid.uuid4()),
            start_timestamp=datetime.now(),
        )

    @property
    def metadata(self) -> dict[str, Any]:
        """When this run started, when it ended and how much it recorded"""
        return {
            "run_id": self.run_id,
            "start_timestamp": self.start_timestamp.strftime(TIMESTAMP_FORMAT),
            "end_timestamp": self.end_timestamp.strftime(TIMESTAMP_FORMAT) if self.end_timestamp else None,
            "snapshot_counts": len(self.snapshots),
        }

    def add_snapshot(self, snapshot: Snapshot[StateModel]) -> None:
        """Add a new snapshot to this run"""
        self.snapshots.append(snapshot)

    def complete(self) -> None:
        """Mark this run as complete"""
        self.end_timestamp = datetime.now()

    def get_final_state(self) -> StateModel | None:
        """Get the final state of this run, or None if the run recorded nothing"""
        if not self.snapshots:
            return None

        return self.snapshots[-1].state_data

class StateMachine[StateModel: BaseModel]:
    """Run a graph of steps over a state, recording every state it passes through"""

    def __init__(self, state_model: type[StateModel]):
        """
        Initialize a StateMachine instance

        Args:
            state_model: The model every state flowing through the workflow conforms to
        """
        self.state_model = state_model
        self.steps: dict[str, Step[StateModel]] = {}
        self.transitions: dict[str, list[Transition[StateModel]]] = {}

    def __str__(self) -> str:
        return f"StateMachine(schema={list(self.state_model.model_fields.keys())})"

    def __repr__(self) -> str:
        return self.__str__()

    def add_steps(self, steps: list[Step[StateModel]]) -> None:
        """
        Add steps to the workflow

        Args:
            steps: The steps to make available to the workflow
        """

        for step in steps:
            self.steps[step.step_id] = step

    def connect(
        self,
        source: Step[StateModel] | str,
        targets: Step[StateModel] | str | list[Step[StateModel] | str],
        condition: Callable[[StateModel], str | list[str] | Step[StateModel] | list[Step[StateModel]]] | None = None,
    ) -> None:
        """
        Connect a step to the step(s) that may follow it

        Args:
            source: The step the transition leaves from
            targets: The step(s) the transition may lead to
            condition: Optional callable choosing among the targets at runtime, by step or by id
        """

        source_id = source.step_id if isinstance(source, Step) else source
        target_list = targets if isinstance(targets, list) else [targets]
        target_ids = [target.step_id if isinstance(target, Step) else target for target in target_list]

        transition = Transition[StateModel](source=source_id, targets=target_ids, condition=condition)
        self.transitions.setdefault(source_id, []).append(transition)

    async def run(self, state: StateModel) -> Run[StateModel]:
        """
        Run the workflow from its entry point until it terminates

        Args:
            state: The state to start the workflow with

        Returns:
            The completed run, holding a snapshot of every step it executed

        Raises:
            ValueError: If the initial state shares no field with the state model
            StateMachineError: If the workflow has no single entry point, or a step leads nowhere
            NotImplementedError: If a step resolves to more than one next step
        """

        # Validate that state has at least one field from the state model
        expected_fields = self.state_model.model_fields
        state_fields = set(type(state).model_fields)

        if not state_fields.intersection(expected_fields):
            raise ValueError(f"Initial state must have at least one field from the schema. Expected fields: {list(expected_fields.keys())}")

        entry_points = [step for step in self.steps.values() if isinstance(step, EntryPoint)]

        if not entry_points:
            raise StateMachineError("No EntryPoint step found in workflow")

        if len(entry_points) > 1:
            raise StateMachineError("Multiple EntryPoint steps found in workflow")

        # Create a new run for this execution
        current_run: Run[StateModel] = Run.create()
        current_step_id = entry_points[0].step_id

        while current_step_id:
            step = self.steps[current_step_id]

            if isinstance(step, Termination):
                break

            # Replace state entirely
            state = await step.run(state, self.state_model)

            # Create and add snapshot to the current run
            current_run.add_snapshot(Snapshot.create(copy.deepcopy(state), self.state_model, current_step_id))

            next_steps: list[str] = []

            for transition in self.transitions.get(current_step_id, []):
                next_steps += transition.resolve(state)

            if not next_steps:
                raise StateMachineError(f"No transitions found from step: {current_step_id}")

            if len(next_steps) > 1:
                raise NotImplementedError("Parallel execution not implemented yet.")

            current_step_id = next_steps[0]

        current_run.complete()

        return current_run
