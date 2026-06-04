from datetime import timedelta
from temporalio import workflow
import asyncio

with workflow.unsafe.imports_passed_through():
    from .activities import greet, increment
    from .activities import DemoData

@workflow.defn
class SayHelloWorkflow:
    def __init__(self):
        self._job_start_time = 0
        self._last_activity_start_time = 0
        self._paused = False
        self._current_stage = 1
    
    @workflow.query
    def current_stage(self) -> int:
        return self._current_stage
    
    @workflow.query
    def current_status(self) -> str:
        if self._paused:
            return "PAUSED"
        else:
            if self._current_stage < 1_000_000_000:
                return "RUNNING"
            else:
                return "COMPLETED"
            
    @workflow.query
    def job_start_time(self):
        return self._job_start_time
    
    @workflow.query
    def current_activity_time(self) -> int:
        return self._current_stage

    @workflow.signal
    async def resume(self):
        self._paused = False

    @workflow.signal
    async def pause(self):
        self._paused = True

    @workflow.run
    async def run(self, name: str) -> str:
        
        # Never change a workflow state inside an acctivity
        # instead make the functin argument object and pass that to the function
        self._job_start_time = workflow.now()

        for i in range(0, 1_000):
            self._last_activity_start_time = workflow.now()

            await workflow.wait_condition(lambda: not self._paused)
            fun_arg = DemoData(self._current_stage)
            
            self._current_stage = await workflow.execute_activity(
                increment,
                args=[fun_arg],
                schedule_to_close_timeout=timedelta(seconds=10),
            )

            await asyncio.sleep(10) # only for pause resume testing