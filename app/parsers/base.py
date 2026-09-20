from abc import ABC, abstractmethod

from app.schemas.parser import ParseResult


class BaseParser(ABC):

    @abstractmethod
    def parse(self, url: str) -> ParseResult:
        pass
