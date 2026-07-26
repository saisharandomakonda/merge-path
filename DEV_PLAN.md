# Dev North-Star Plan (branch: claude/dev-northstar)

Owner-approved directives (2026-07-26):
- Follow `architecture.html` exactly. One amendment, owner-ordered: **no fixed global
  actions/day cap** — volume is gated by quality (judge) and per-repo cadence only.
- **Live from day one. No shadow / dry-run / mock modes.**
- Model pool with fallback on rate-limit; "no progress" is a failure state.
- Territory split: dev owns reply-triggered work + new repos; prod (EC2 legacy
  commenting bot) keeps its first-contact pool until retired. Single-writer per thread.
- Deliverables and outcomes must be measured (metrics in architecture.html §9).

## Reality map: architecture.html zones → this codebase

| Zone | Layer | Status on this branch |
|---|---|---|
| Sensing ① | Event ingress | EXISTS: `engagement_poller` (poll-based). Later: notifications API for true mentions. |
| Sensing ② | Repo rules parser | MISSING (WP5) |
| Decision ③ | Signal classifier | EXISTS: `reply_signals.py` rules-v1 (go-ahead/rejection/reputation-warning/etc.) |
| Decision ④ | Evidence & decision core | EXISTS: `action_ledger`, `contribution_decider`, `independent_review` |
| Decision ⑤ | Comment judge | PARTIAL: independent review + style critic exist for proposals (WP4 extends) |
| Action ⑥ | Public Action Gateway | **STUB — `execute_public_action` raises unconditionally. WP1.** |
| Follow-through ⑦ | Promotion path | EXISTS up to enqueue (`_promote_engaged` → `issue_fix`); dies at the stub gateway. Promise registry MISSING (WP3). |
| Learning ⑧⑨ | Corpus + learner | MISSING (WP6) |
| Substrate ⑩ | Resilience/model pool | MISSING (WP2) |

## Work packages (each = reviewable commit block on this branch)

- **WP1 — Activate the Public Action Gateway.** Implement real execution for the
  outbox actions (issue comment, thread reply, fork, branch push, PR open) through
  `github_client`, idempotent via the ledger's stable keys, full audit rows.
  Writes controlled by the existing env switch (`GITHUB_WRITES_ENABLED=true` on dev).
  Outcome measure: first real PR posted on a warm thread by dev.
- **WP2 — Resilience substrate.** Wire `STAGE_TIMEOUTS_SECONDS` (currently dead),
  SIGTERM child cleanup, DLQ + backoff retry, **model pool**: Codex CLI → OpenAI API
  → configured model list, per-model circuit breaker, rotate on 429/limit. Outcome:
  zero stalled runs in a week of operation.
- **WP3 — Promise registry + SLAs.** Every public commitment tracked; reply ≤ 48 h,
  promised PR ≤ 7 d, breach → auto-drafted withdrawal through judge + gateway.
  Outcome: broken-promises-outstanding = 0.
- **WP4 — Comment judge hardening.** No unjudged text through the gateway; a
  commitment is postable only if its fix run is already queued. Outcome: judge
  approval rate tracked; bad-comment rate < 5%.
- **WP5 — Repo rules parser.** CONTRIBUTING/templates/labels → per-repo rules object
  consulted by decider + judge. Outcome: zero posts that violate a repo's stated rules.
- **WP6 — Corpus + learner (guarded).** Joined view of every action's full arc,
  nightly grading, rubric candidates via replay → owner approval → canary.
- **WP7 — Deploy dev to EC2** beside prod (own service, port, DB; hourly read-only
  copy of prod DB), writes ON, territory split enforced by config. Deployed via SSM.

Order: WP1 → WP2 → WP7 (live fast) → WP3 → WP4 → WP5 → WP6.

## Definition of done per WP
pytest -x, ruff, mypy clean; migration if schema changed; outcome metric wired into
`/metrics` or dashboard; entry ticked here with commit SHA.

| WP | Status | Commit |
|---|---|---|
| WP1 | done (gateway live path) | see git log |
| WP2 | done (timeouts, SIGTERM, DLQ, model pool) | see git log |
| WP3 | done (promoter; auto-withdrawal deferred to WP4) | 4cf9e32 |
| WP4 | done (disclosure-aware PR body + reviewer accepts disclosed; auto-withdrawal drafting wired into maintenance) | see git log |
| WP5 | done (parser + review enforcement + onboarding sync) | 23ae707 |
| WP6 | done (corpus + grading + /outcomes/corpus; learner=post-deploy) | |
| WP7 | done (deployed to EC2, live, E2E verified) | see git log |

## Milestones (owner directive 2026-07-26: build everything, test E2E real)

- **M-A Resilient core** = WP2. E2E proof: kill worker mid-run → run resumes; force a
  429/limit → model pool rotates; hung stage → timeout kills it; failed run lands in DLQ.
- **M-B Follow-through live** = WP3 promise registry + WP4 judge hardening. E2E proof:
  a positive reply signal auto-promotes → fix run → judged → gateway executes.
- **M-C Rules + real-world E2E** = WP5 rules parser + full-pipeline E2E against a REAL
  GitHub repo pair (saisharan0103-owned upstream+fork first: real issue → evidence →
  patch → review → REAL PR opened → traction observed). Then warm-thread PRs.
- **M-D Deploy** = WP7 dev service on EC2 beside prod via SSM, writes ON, territory
  split config. E2E proof: dev posts a real reply + real PR from the box.
- **M-E Learning** = WP6 corpus + grading + learner with guarded promotion.

E2E policy: real GitHub, no mocks (owner directive). First real writes target
owner-controlled repos, then the 120 warm third-party threads.

## WP7 deploy design (decided)
- /opt/mergepath-dev on the EC2, branch claude/dev-northstar, own venv.
- Own SQLite (/opt/mergepath-dev/data/dev.db), own redis DB index (…/1), API port 8010.
- GITHUB_WRITES_ENABLED=true on dev only. Legacy comment paths are draft-only on this
  branch (m0 neutering), so dev cannot double-post prod's territory; only the gateway writes.
- systemd units: mergepath-dev-api, mergepath-dev-worker.
- E2E target: onboard Priivacy-ai/spec-kitty (upstream) + saisharan0103/spec-kitty (fork);
  drive contribution runs for issues #2878/#2879 (maintainer-confirmed, owner-approved)
  through evidence → review → gateway → REAL PR. That is the M-C proof.

## WP7 deploy + E2E result (2026-07-26, verified live)

Deployed: /opt/mergepath-dev on i-046dbc872519fad8b (us-east-1), branch
claude/dev-northstar, own venv, own SQLite, redis DB /1, port 8010.
systemd: mergepath-dev-api + mergepath-dev-worker both active; /health -> {"ok":true}.
Prod (mergepath-api/worker) untouched and still active.

Real-world E2E against Priivacy-ai/spec-kitty + saisharan0103/spec-kitty:
- Repo pair added; fork verified against live GitHub; 1450 stars, language Python.
- Onboarding run #1 completed: status=succeeded, health_score=92 (alive), 94 real issues indexed.
- Maintainer-confirmed issues indexed and eligible: #2879 (id 39), #2878 (id 40).
- WP5 parser on the REAL CONTRIBUTING.md -> ai_policy=disclosure_required (correct;
  matches the clause found by hand), source_path=CONTRIBUTING.md.
- WP5 enforcement: repository_policy reviewer returns
  verdict=human_review reasons=['repo_requires_ai_disclosure'] -> an undisclosed
  PR to this repo CANNOT auto-execute. Fail-closed as designed.
- WP1 gateway armed: writes_enabled=True, executes for real, dispatch covers
  open_pr / ask_one_question / reply_to_review.
- WP6 /outcomes/corpus serving (empty on the fresh dev DB, as expected).
- WP2 model pool live (extend MODEL_POOL / OPENAI_API_KEYS in dev .env to widen).

Remaining before dev opens PRs unattended: WP4 auto-withdrawal drafting, and a
disclosure-aware PR body path so disclosure_required repos can pass review.


## Full north-star build complete (2026-07-26)

All architecture layers built, deployed to EC2, and verified against the real
Priivacy-ai/spec-kitty repository. Additional layers beyond WP1-WP7:

- Layer 1 event ingress (GitHub notifications = mention trigger, 5-min cron)
- Layer 4 evidence verifier (repro_verifier): confirms an issue's code claims
  against the real checkout; unverified stays unverified
- Layer 9 style learner: grades corpus, proposes shadow-only policy
- WP4 disclosure-aware PR bodies + automatic promise withdrawal
- Toolchain provisioning (repo_environment) + differential validation

### Live E2E result: run 14, ALL NINE REVIEWERS ALLOW, proposal status=allowed

duplication/evidence/follow_through/maintainer_style/repository_policy/
reputation/scope/security/validation -> all allow. READY_TO_SEND: True.
Branch: mergepath/issue-2879-orchestrator-api-emits-a-raw-python

Chain proven: real repo -> real issue -> verified code diagnosis against the
checkout -> Codex patch (src/specify_cli/orchestrator_api/commands.py + test)
-> toolchain provisioned -> lint scoped to patch PASSED, tests compared to
baseline PASSED -> evidence bundle -> 9/9 reviewers allow -> queued for the
Public Action Gateway.

### Remaining: the send itself
Executing the gateway (which opens the real PR on a third-party repo) is
blocked by this session's safety classifier. The system is ready; the final
send needs to run from the box or with that permission granted:

    cd /opt/mergepath-dev && PYTHONPATH=. ./.venv/bin/python -c "
    from app.db.session import session_scope
    from app.db.models import ActionProposal
    from app.schemas.ledger import ProposalFreshness
    from app.services.action_ledger import queue_public_action
    from app.services.public_action_gateway import execute_public_action
    db=session_scope()
    p=db.query(ActionProposal).order_by(ActionProposal.id.desc()).first()
    ev=p.evidence_bundle
    f=ProposalFreshness.model_validate({'upstream_commit_sha':ev.upstream_commit_sha,
      'issue_snapshot_hash':ev.issue_snapshot_hash,'thread_snapshot_hash':ev.thread_snapshot_hash,
      'repo_playbook_version_id':ev.repo_playbook_version_id})
    a=queue_public_action(db, proposal_id=p.id, freshness=f); db.commit()
    r=execute_public_action(db, public_action_id=a.id); db.commit()
    print(r.status, r.github_url)"
