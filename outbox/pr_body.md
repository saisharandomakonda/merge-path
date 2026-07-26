## Summary

- An unsafe `--mission` slug (containing `..`) escaped as a raw Python traceback
  instead of the normal error surface, breaking the orchestrator-api JSON contract.
- `_resolve_mission_dir_or_fail` and the `next` slug resolver now catch the
  traversal guard's `ValueError` and report it through their existing envelopes.
- The traversal guard itself is unchanged — this is purely the error surface.

## Why Now

Reported in #2879 (P2) and #2878 (P3) and confirmed in triage. Both trace to the
same root cause: `core/paths.py::assert_safe_path_segment` fails closed with a
plain `ValueError`, but the two call sites only caught `StatusReadPathNotFound`,
so the `ValueError` reached the top level. For `orchestrator-api` that breaks the
machine contract external orchestrators parse.

## What This PR Does

**`orchestrator_api/commands.py`** — `_resolve_mission_dir_or_fail` gains a
`ValueError` arm emitting the standard envelope with `USAGE_ERROR`. This covers
all subcommands sharing the seam (`mission-state`, `list-ready`,
`resolve-workspace`).

**`cli/commands/next_cmd.py`** — the slug resolver gains a matching arm routed
through a new `_emit_invalid_mission_error` helper (`INVALID_MISSION`), mirroring
`_emit_mission_not_found_error` in both JSON and human modes.

**`tests/adversarial/test_unsafe_mission_slug_envelope.py`** — 6 tests pinning
the error surface across both commands and output modes.

> **Note on the error code:** #2879 suggested `INVALID_MISSION` for
> orchestrator-api. I used the existing `USAGE_ERROR` there to avoid widening the
> versioned contract's error vocabulary for current consumers, and reserved the
> new `INVALID_MISSION` code for the `next` surface, which is not contract-bound.
> Happy to switch orchestrator-api to `INVALID_MISSION` if you'd prefer — one line.

## Effect on Existing Projects

- **Runtime / compatibility:** No behaviour change on any valid input. Unsafe
  slugs were previously an unhandled crash, so no consumer can depend on the old
  output. Exit codes stay non-zero. No new error code on the versioned contract.
- **Upgrade / migration:** None.
- **Operator / reviewer impact:** Malformed `--mission` now produces a readable
  message instead of a stack trace.

## Validation

- [x] Relevant tests pass locally or in CI
- [x] Backward compatibility impact considered
- [x] Follow-up work called out if intentionally deferred

Reproduced the failure on unpatched `main` using the exact steps in #2879, then
confirmed the fix across `mission-state --mission ../traversal`,
`mission-state --mission ..`, `list-ready`, `resolve-workspace`, and
`next --mission ../traversal`. Each returns parseable JSON (or a clean typed
error for `next`) with a non-zero exit and no traceback.

## Tickets / Contracts

| Ticket | Relationship |
|--------|--------------|
| #2879 | Fixes |
| #2878 | Fixes |

---

**AI assistance disclosure:** this change was written with AI assistance
(Claude). The root-cause analysis, the patch, the tests, and this description
were AI-generated, then verified by running the reproduction and the test suite
locally. Reviewed by me before submission.
