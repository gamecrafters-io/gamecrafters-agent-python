from ..messages import BaseMessage, SystemMessage, UserMessage

# Instructions the retrieved context is answered under
SYSTEM_INSTRUCTIONS = "You are an assistant for question-answering tasks."

def build_context(documents: list[str]) -> str:
    """
    Join retrieved documents into the context block a prompt carries

    Args:
        documents: The documents the retrieval matched, most related first

    Returns:
        The documents as one block of text
    """

    return "\n\n".join(documents)

def build_messages(question: str, documents: list[str]) -> list[BaseMessage]:
    """
    Build the prompt that answers a question from retrieved context

    Args:
        question: The question to answer
        documents: The documents the retrieval matched

    Returns:
        The system and user messages to send to the LLM
    """

    return [
        SystemMessage(content=SYSTEM_INSTRUCTIONS),
        UserMessage(
            content=(
                "Use the following pieces of retrieved context to answer the question. "
                "If you don't know the answer, just say that you don't know. "
                f"\n# Question: \n-> {question} "
                f"\n# Context: \n-> {build_context(documents)} "
                "\n# Answer: "
            )
        ),
    ]
