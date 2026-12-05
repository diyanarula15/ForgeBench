from typing import Protocol

class ComplexityBlock(Protocol):
    name: str
    lineno: int
    complexity: int

def cc_visit(code: str) -> list[ComplexityBlock]: ...
