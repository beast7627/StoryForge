from abc import ABC, abstractmethod
from dataclasses import dataclass

@dataclass(frozen=True)
class ProviderStatus:
    available: bool
    provider: str
    detail: str
    models: tuple[str, ...] = ()

class TextGenerationProvider(ABC):
    @abstractmethod
    async def status(self) -> ProviderStatus: ...

    @abstractmethod
    async def generate(self, prompt: str, *, model: str | None = None) -> str: ...
