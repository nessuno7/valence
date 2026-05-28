from fastapi import FastAPI
from pydantic import BaseModel

app = FastAPI()

@app.get("/")
def root():
    return {"message": "Hello World"}

'''
# Dataclass used for building workflows

class WorkflowBuilderIn(BaseModel):




# API endpoint for saving the worflow to DB
@app.post("/workflows")
async def create_worflow():
    return 

@app.patch("/workflows")
async def update_workflow():

'''

# POST "/worflows/{workflowId}/runs"
# creates run, with runId

@app.post("/worflows/{workflowId}/runs")
async def start_workflow(workflowId: int):
    
    return {}


'''
        GET "/worflows/{workflowId}/runs"
        gets logs of all runs for workflowId
        LOGS:
        - STATUS:
        - SUCCESS
        – RUNNING
        - FAILED 
        - start time
        - stage (e.g 3/4)
        - stage run time 
'''

@app.get("/worflows/{workflowId}/runs")
async def log_workflows(workflowId: int):
    # for loop where all logs from all workflows are logged
    # from DB get all runId and print all logs
    return {}

@app.get("/worflows/{workflowId}/runs/{runId}")
async def log_workflow(workflowId: int, runId: int):
    return {}




@app.post("/worflows/{workflowId}/runs/{runId}/stops")
async def stop_workflow(workflowId: int, runId: int):
    return {}



@app.post("/worflows/{workflowId}/runs/{runId}/resume")
async def resume_workflow(workflowId: int, runId: int):
    return {}






