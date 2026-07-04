"""DAG Workflow: parallel task execution for independent steps.

Phase 2: Simple DAG support — tasks with depends_on=[] can run in parallel.
"""

from __future__ import annotations

import asyncio
import logging
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from agentos.core.models import TaskPlan, TaskItem, StepResult

logger = logging.getLogger(__name__)


class DAGExecutor:
    """Executes tasks in a DAG topology with parallel branches.

    Tasks without dependencies (or whose dependencies are all completed)
    are executed concurrently. Tasks with dependencies wait.

    Usage:
        dag = DAGExecutor(orchestrator)
        results = await dag.execute(plan)
    """

    def __init__(self, orchestrator) -> None:
        self._orch = orchestrator

    async def execute(self, plan: "TaskPlan") -> list["StepResult"]:
        """Execute a plan with DAG-aware parallel scheduling.

        Returns results in task_id order.
        """
        tasks = {t.task_id: t for t in plan.tasks}
        completed: dict[int, "StepResult"] = {}
        pending = set(tasks.keys())

        # Build dependency graph
        deps: dict[int, list[int]] = {}
        for t in plan.tasks:
            dep_list = t.params.get("depends_on", []) if t.params else []
            if isinstance(dep_list, int):
                dep_list = [dep_list]
            deps[t.task_id] = list(dep_list) if dep_list else []

        # Execute in waves
        while pending:
            # Find all tasks whose dependencies are satisfied
            ready = [
                tid for tid in pending
                if all(d in completed for d in deps.get(tid, []))
            ]

            if not ready:
                # Deadlock — remaining tasks have circular dependencies
                logger.error("DAG deadlock: circular dependencies in tasks %s", pending)
                for tid in pending:
                    t = tasks[tid]
                    from agentos.core.models import StepResult
                    completed[tid] = StepResult(
                        task_id=tid, success=False,
                        error="DAG deadlock: unsatisfied dependencies"
                    )
                break

            # Execute ready tasks in parallel
            logger.info("DAG: executing %d tasks in parallel: %s", len(ready), ready)

            async def run_one(task_id: int):
                task = tasks[task_id]
                # Wait if paused
                while self._orch._state_machine.current.name == "PAUSED" and not self._orch._cancelled:
                    await asyncio.sleep(0.2)
                if self._orch._cancelled:
                    from agentos.core.models import StepResult
                    return task_id, StepResult(
                        task_id=task_id, success=False, error="Cancelled"
                    )
                result = await self._orch._execute_task(task)
                await self._orch._observe_step(task, result)
                return task_id, result

            # Run all ready tasks concurrently
            coros = [run_one(tid) for tid in ready]
            done_results = await asyncio.gather(*coros, return_exceptions=True)

            for dr in done_results:
                if isinstance(dr, Exception):
                    logger.error("DAG task failed with exception: %s", dr)
                    continue
                task_id, result = dr
                completed[task_id] = result
                pending.discard(task_id)

                # Push step update
                from agentos.core.models import WSMessage
                await self._orch._push_ws(WSMessage(
                    type="step_complete",
                    task_id=str(task_id),
                    data={
                        "task_id": task_id,
                        "status": result.success,
                        "description": result.description,
                        "error": result.error,
                    },
                ))

        # Return results in original task order
        return [completed.get(t.task_id) for t in plan.tasks]
