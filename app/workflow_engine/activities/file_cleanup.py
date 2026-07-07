from temporalio import activity


@activity.defn
async def cleanup_run_files(workflow_id: str, store_id: str, user_id: str) -> int:
    # Resolve the graph's store (default or the user's) from its ref id and reap this
    # run's intermediates there. Lazy import: keeps boto3/DB out of the module import
    # graph pulled into the workflow sandbox via base_executor.
    from ..bindings.cloud_store import get_cloud_store

    count = get_cloud_store(store_id, user_id).delete_prefix(f"runs/{workflow_id}/")
    print(f"Deleted {count} intermediate files")
    return count