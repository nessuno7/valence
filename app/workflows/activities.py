from temporalio import activity
from dataclasses import dataclass


@activity.defn
async def greet(name: str) -> str:
    return f"Hello {name}"


# Testing with more complex dataclass object
@dataclass
class DemoData:
    number: int

@activity.defn
async def increment(input: DemoData) -> int:
    input.number =  input.number +1
    return input.number
    

