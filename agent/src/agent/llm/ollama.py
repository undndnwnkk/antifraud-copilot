from agent.llm.base import Message, Response, ToolSpec


class OllamaProvider:
    def __init__(self, model_name: str) -> None:
        raise NotImplementedError(f"ollama is not implemented yet (model {model_name})")

    def complete(self, system: str, messages: list[Message], tools: list[ToolSpec]) -> Response:
        raise NotImplementedError("ollama is not implemented yet")
