# SANAD Runtime Composition

## Supported production construction path

Use `RuntimeComposition` as the composition root when constructing a durable task runner or command execution adapter:

- It creates `TaskRegistry` and `RuntimeCheckpointStore` against one file-backed SQLite database.
- It rejects a non-callable task policy resolver.
- It creates one `AuditedToolBroker` bound to those stores and the configured workspace.
- `task_runner(backend)` always injects that audited broker into `DurableTaskRunner`.
- `execution_backend(task_id, run_id)` verifies the persisted checkpoint-to-task binding before returning the command adapter.

The lower-level constructors remain public for unit tests and migration compatibility. They are not the supported application composition path; production entry points must obtain runners and execution adapters from this composition root.

## Important lifecycle boundary

The composition root does not itself create or transition tasks, start checkpoints, invoke commands, or run project code. The caller must first create and transition the task to `running`, then create a checkpoint whose `task_id` matches. Tool invocation independently rechecks both records and task policy.

The `ExecutionBackend` remains an audited command adapter, not an `AgentBackend` implementation. A planner/executor integration must explicitly call it through the task/run-bound adapter and must not expose raw argv or shell.

## Security boundary

The current command runner is an application-level allowlist and process supervisor. It is not an OS sandbox. Tests and repository code execute with the SANAD process user's operating-system permissions. Do not enable project-code execution in production until an OS-level isolation backend, resource limits, and platform-specific Termux/Linux tests are in place.
