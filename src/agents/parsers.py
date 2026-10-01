from abc import ABC, abstractmethod
from pydantic import BaseModel
from typing import Any
from .messages import AssistantMessage

class OutputParser(BaseModel, ABC):
    @abstractmethod
    def parse(self, assistant_message: AssistantMessage) -> Any:
        pass

class TextOutputParser(OutputParser):
    def parse(self, assistant_message: AssistantMessage) -> str:
        return assistant_message.content or ""

class PydanticOutputParser(OutputParser):
    model: type[BaseModel]

    def parse(self, assistant_message: AssistantMessage) -> BaseModel:
        return self.model.model_validate_json(assistant_message.content or "")
