from abc import ABC,abstractmethod
from collections.abc import Awaitable,Callable
from pathlib import Path
class VideoGenerationProvider(ABC):
    @abstractmethod
    async def available(self)->bool:...
    @abstractmethod
    async def generate(self,workflow:dict,output:Path,should_cancel:Callable[[],Awaitable[bool]]|None=None)->dict:...
