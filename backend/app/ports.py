from typing import Protocol

from app.schemas.planning import (
    ParsedTaskGraph,
    ScheduleProblem,
    ScheduleProposal,
)


class TaskGraphParser(Protocol):
    async def parse(
        self, project_description: str, prd_text: str | None = None
    ) -> ParsedTaskGraph: ...


class ScheduleOptimizer(Protocol):
    def solve(self, problem: ScheduleProblem) -> ScheduleProposal: ...


class PlanningWorkflow(Protocol):
    async def create_plan(self, requirements: str) -> ParsedTaskGraph: ...
