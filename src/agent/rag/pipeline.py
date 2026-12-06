from pydantic import BaseModel
from typing import Any
from ..llm import LLM
from ..state_machine import EntryPoint, Run, StateMachine, Step, Termination
from ..vector_store.base import VectorStore
from .context import build_messages
from .retriever import Retriever

# Define the state model
class RAGState(BaseModel):
    question: str  # The question being answered
    documents: list[str] = []  # Context retrieved for the question
    distances: list[float] = []  # How far each retrieved document sat from the question
    messages: list[Any] = []  # Prompt sent to the LLM, and the reply it produced
    answer: str | None = None  # The answer the LLM produced

class RAG:
    """Answer a question from the documents retrieved for it, rather than from the model alone"""

    def __init__(self, llm: LLM, vector_store: VectorStore):
        """
        Initialize a RAG instance

        Args:
            llm: The LLM that answers the question
            vector_store: The store the context is retrieved from
        """
        self.llm = llm
        self.retriever = Retriever(vector_store)

        # Initialize state machine
        self.workflow = self._create_state_machine()

    def _retrieve_step(self, state: RAGState) -> dict:
        """Step logic: Find the documents most related to the question"""
        retrieval = self.retriever.retrieve(state.question)

        return {
            "documents": retrieval.documents,
            "distances": retrieval.distances,
        }

    def _augment_step(self, state: RAGState) -> dict:
        """Step logic: Build the prompt from the question and what was retrieved"""
        return {
            "messages": build_messages(state.question, state.documents)
        }

    async def _generate_step(self, state: RAGState) -> dict:
        """Step logic: Answer the question from the augmented prompt"""
        assistant_message = await self.llm.invoke(state.messages)

        return {
            "answer": assistant_message.content,
            "messages": state.messages + [assistant_message],
        }

    def _create_state_machine(self) -> StateMachine[RAGState]:
        """Create the internal state machine for the pipeline"""
        machine = StateMachine[RAGState](RAGState)

        # Create steps
        entry = EntryPoint[RAGState]()
        retrieve = Step[RAGState]("retrieve", self._retrieve_step)
        augment = Step[RAGState]("augment", self._augment_step)
        generate = Step[RAGState]("generate", self._generate_step)
        terminate = Termination[RAGState]()

        machine.add_steps([entry, retrieve, augment, generate, terminate])

        # Add transitions
        machine.connect(entry, retrieve)
        machine.connect(retrieve, augment)
        machine.connect(augment, generate)
        machine.connect(generate, terminate)

        return machine

    async def invoke(self, query: str) -> Run[RAGState]:
        """
        Run the pipeline over a question

        Args:
            query: The question to answer

        Returns:
            The completed run, holding a snapshot of every step it executed
        """

        return await self.workflow.run(RAGState(question=query))
