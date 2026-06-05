# Custom application exceptions
#
# Add here when the API grows beyond simple 404/422 patterns:
#
# class NotFoundError(Exception):
#     # raise in repositories instead of returning None,
#     # caught by a global exception handler in main.py → 404
#
# class AuthorizationError(Exception):
#     # raise when a user tries to access another user's resource,
#     # caught by a global exception handler in main.py → 403
#
# class WorkflowConflictError(Exception):
#     # raise when trying to start a duplicate workflow,
#     # caught by a global exception handler in main.py → 409
