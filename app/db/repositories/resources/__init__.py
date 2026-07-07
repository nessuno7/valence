"""Credential stores, one module per resource kind (db_connections,
cloud_services, …). Each is user-scoped and encrypts its own secret on write;
the plaintext is decrypted only by the runtime binding resolver. Parallel to
`app/api/routers/resources/` and `app/workflow_engine/bindings/`."""
