from temporalio import activity

from ...cloud_storage.object_store import get_object_store

@activity.defn
async def cleanup_run_files(workflow_id: str) -> int:
    count = get_object_store().delete_prefix(f"runs/{workflow_id}/")
    print(f"Deleted {count} intermediate files")
    return count