# Decisions

| ID | Decision | Rationale |
| --- | --- | --- |
| D-001 | `TODO.md` is the sole current execution state source. | Prevents competing progress records. |
| D-002 | `rollback/pre-full-b-4ef16e2` is the first-round rollback reference. | It resolves to the verified pre-change baseline. |
| D-003 | B0 records a sanitized operational manifest only. | Runtime configuration may contain secrets and identifiers. |
| D-004 | B1 is constrained to Router code, schema, focused tests, and state documents. | Keeps the first change independently reversible. |
| D-005 | Router ordinary-path behavior becomes metadata-only. | Native AstrBot regains the single execution, Provider, tool, response, and terminal authority. |
| D-006 | Commands, mailbox cancellation, and background notifications are not ordinary reply behavior. | Their semantics require later dedicated migration work rather than accidental deletion. |
| D-007 | Shadow mode is not an execution-authority control. | It still commits executable route state in the current implementation. |
| D-008 | B1 uses default-off Router takeover gates. | This safely makes ordinary routing metadata-only while retaining isolated special paths for later migration. |
