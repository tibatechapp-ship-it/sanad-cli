# Runtime execution composition

The durable execution path must be constructed through `RuntimeComposition.build`.
The factory fails closed unless all of the following are true:

- A non-empty task and run identity is supplied; the current durable runner's
  persisted identity model requires these identifiers to be equal.
- A concrete `ExecutionBackend` and `AuditedToolBroker` are supplied.
- The execution backend uses that exact audited broker and is bound to the same
  task/run identity.
- The broker uses the exact runtime checkpoint store supplied to the factory.
- The task registry and checkpoint store share one SQLite database.
- The AgentBackend exposes the exact composed execution backend as
  `execution_backend`; implementations must delegate process execution to it
  and must not provide a generic subprocess or shell fallback.

The factory injects the mandatory broker into `DurableTaskRunner`, so pending
tool invocations are checked during resume and finalization uses the broker's
atomic tool-gate close. Constructing `DurableTaskRunner` directly remains a
low-level API for existing tests and compatibility; production composition
must use this factory.

This is an application-level composition and audit boundary, not an OS sandbox.
It does not authorize running untrusted project code. OS isolation, resource
limits enforced outside the child process, and platform-specific sandbox
verification remain required before enabling project test/build execution.
