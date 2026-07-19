# PRD: Autonomous OSS Contribution Agent

**Status:** v1 — Build Spec
**Last updated:** May 2026

---

## 1. Problem

Picking and contributing to OSS repos manually is slow. Most contributors get ignored because they ship low-quality PRs, comment "can I work on this?", or pick dead repos.

We're building an agent that behaves like a senior contributor: scores repos,
learns merge culture, picks small reproducible issues, ships clean PRs, follows
through on review, and improves from verified outcomes.

**Autonomy is earned through replay, shadow, canary, and rollback gates.** Human
approval remains part of policy promotion and early public-action canaries.

---

## 2. Goals

- Autonomously contribute to OSS repos with real merge probability
- Maintain a 100-200 repository working pool while limiting expensive pipeline
  execution to the configured concurrency
- Skip what we can't reproduce — never engage without proof
- Track every PR's traction and adapt strategy per repo
- Learn from versioned GitHub outcomes without live self-modification
- Full UI to monitor, override, and analyze

## 3. Non-Goals (v1)

- UI/visual bug fixes (CSS, layout, mobile, browser-specific)
- Issues needing paid services or external accounts
- Big refactors, security fixes, payment/auth changes
- Semantic code retrieval and PR memory — deferred
- Multi-tenant — single-user app

---

## 4. Core Principles (hard rules)

1. One PR = one problem
2. Smallest possible diff
3. Verify before public action; comment only when it adds a new checkable fact
4. Skip silently when confidence < 0.7
5. Spread across repos in round-robin order, never spam one
6. Tests added when relevant
7. Maintainer-friendly PR template enforced
8. No formatting noise, no opportunistic cleanup
9. One audited gateway for every external write
10. Learning may propose policy; it cannot bypass guardrails or deploy itself

---

## 5. User Flow (high level)

1. User adds a repo by entering **two URLs**: upstream (main repo) and fork (user's fork)
2. Agent scores health → if green, scans repo, learns merge culture
3. Agent selects an issue and builds an immutable evidence bundle
4. Agent chooses one path: contribute, ask one precise question, reply to
   review, or skip silently
5. Independent reviewers apply policy, evidence, scope, validation, security,
   duplication, and reputation gates
6. Approved work executes through the idempotent Public Action Gateway
7. Agent follows PR review and maintainer requests through completion
8. Outcome observer records GitHub truth and builds versioned labels
9. Candidate policy changes pass replay → shadow → approval → canary → rollback
10. User sees outcomes, evidence, action queue, and learning state in dashboard

---

## 6. System Layers

```
[Repo: upstream URL + fork URL]
    ↓
[Layer A: Health Scorer]            → alive / weak / stale → skip if dead
    ↓
[Layer 1: Profile (READMEs, etc)]
    ↓
[Layer 2: Code Map]
    ↓
[Layer B: PR Pattern Analyzer]      → last 20–40 merged PRs of upstream
    ↓
[Layer 0: No-Brainer Scanner]       → docs/setup friction
    ↓
[Candidate Selector]                → upstream issues only
    ↓
[Evidence Engine]                   → repro/diagnosis + immutable bundle
    ↓
[Contribution Builder]              → smallest patch + focused tests
    ↓
[Independent Self-Review]           → allow / human review / block
    ↓
[Public Action Gateway]             → idempotent fork/PR/comment/reply
    ↓
[Outcome Observer + Follow-through]
    ↓
[Offline Learner]                   → candidate policy only
    ↓
[Replay → Shadow → Approval → Canary → Rollback]
```

See `specs/08_self_improving_contribution_architecture.md` for the component
boundaries and guarded learning contract.

---

## 7. Multi-Language Support (v1)

Validation, sandbox setup, and patch generation must work for:

- **Python** (pip, poetry, pipenv)
- **JavaScript / TypeScript** (npm, pnpm, yarn)
- **Go** (go modules)
- **Rust** (cargo)
- **Java** (maven, gradle)

Detector inspects `package.json`, `pyproject.toml`, `go.mod`, `Cargo.toml`, `pom.xml`, `build.gradle` to identify stack. See `policies/validation_policy.md`.

---

## 8. Key Concepts

### 8.1 Repo with Upstream + Fork

A `Repository` row stores **both** URLs:
- `upstream_url` — the project's official repo (where issues live, where PRs are sent to)
- `fork_url` — the user's personal fork (where branches and commits are pushed)

Agent reads issues and PRs from upstream, pushes branches to fork, opens PRs from `fork:branch` → `upstream:default_branch`.

### 8.2 Branch per issue

Every issue gets its own branch:
```
mergepath/issue-{number}-{slug}
mergepath/no-brainer-{type}-{timestamp}
```

### 8.3 Reproduction confidence gate

Reproduction confidence < 0.7 → skip silently, never comment, never PR.

### 8.4 Traction-driven strategy

Per-repo verdict updates after every PR's buffer expires:
- 🟢 GREEN — continue, escalate
- 🟡 YELLOW — 1–2 more no-brainers, watch
- 🔴 RED — cooldown 30 days, recheck once
- ⛔ BLACKLIST — permanent

---

## 9. Frontend Pages (Dark Operations Theme)

### Theme tokens
- Background: `#080B10`
- Surfaces: `#10151D` and `#151C26`
- Text: `#E7EDF4`; muted text: `#AAB4C2`
- Borders: `#2A3441`
- Accents: green `#5EE28B`, rose `#FB7185`, blue `#76A9FA`, amber `#FBBF24`
- Headings: `Source Serif Pro` / `Lora`
- Body: `Inter` / `IBM Plex Sans`
- Mono: `JetBrains Mono`
- Borders ≤ 4px radius
- Dense tables, no card bloat
- All pages use the dark tokens; there is no light-mode surface in v1.

### Pages

| Route | Purpose |
|---|---|
| `/results` | Results dashboard - comment engagement, human/maintainer/contributor/bot replies, outcomes, and repository ranking |
| `/` | Operations dashboard - worker health, scheduler state, activity, verdict distribution, and funnel |
| `/repos` | Repo table — sortable, filterable |
| `/repos/:id` | Repo detail — tabs: Overview, Health, Code Map, PR Patterns, No-Brainers, Issues, PRs, Strategy, Logs |
| `/scores` | Repo scores leaderboard |
| `/issues` | All issues across repos, filterable |
| `/issues/:id` | Issue detail — body, score breakdown, repro logs, comment, PR link |
| `/prs` | All PRs, "By Repo" or "All" view |
| `/prs/:id` | PR detail — body, diff stats, traction timeline, buffer countdown |
| `/strategy` | Per-repo strategy table, cooldown queue, blacklist |
| `/activity` | Live agent activity log |
| `/settings` | PAT, fork credentials, sandbox toggle, buffer multiplier, pause-all |

### Add Repo modal

Two inputs:
1. **Upstream Repo URL** — `github.com/owner/repo`
2. **Your Fork URL** — `github.com/your-username/repo`

Agent verifies fork is actually a fork of upstream via GitHub API.

---

## 10. Acceptance Criteria (high level)

See `checklists/acceptance_criteria.md` for full list.

Top-level:
1. Add repo → health + verdict shown within 60s
2. Profile + code map + PR patterns within 5 minutes
3. No-brainer opportunities listed
4. Agent opens work only after evidence, review, policy, and idempotency gates
5. Buffer + traction tracking visible
6. Strategy verdict updates automatically
7. Results dashboard shows accurate 7-day, 30-day, and all-time comment outcomes
8. Pause toggle works per repo
9. All 12 specified pages functional
10. Dark operations theme applied consistently
11. Every external write resolves to an evidence bundle, reviewer decisions,
    policy version, and public-action receipt
12. Policy candidates cannot activate without replay, shadow, human approval,
    canary budget, and rollback

---

## 11. Out of Scope (v2 backlog)

- Multi-user / teams
- Public deployment
- Notifications (email, Slack)
- Visual bug reproduction
- Repo recommendation engine

---

## 12. Risks

| Risk | Mitigation |
|---|---|
| GitHub rate limit | Authenticated PAT (5000/hr), aggressive caching, exponential backoff |
| Codex generates bad code | Guardrails + 2 retries + abandon-and-log |
| Flagged as spam | Spread repos, conservative buffers, never re-PR closed PR |
| Reward hacking toward activity | Lexicographic safety/quality/outcome objective; activity is diagnostic only |
| Unsafe self-modification | Learner proposes bounded immutable policy versions; human promotion and rollback required |
| Duplicate or ambiguous GitHub writes | Transactional outbox, stable idempotency key, and external reconciliation |
| Sandbox security | Subprocess with timeout in dev, Docker prod |
| PAT compromise | Encrypted at rest, env var only |
| Fork out of sync | Auto-rebase from upstream before each branch |

---

## 13. Definition of Done

See `checklists/done_checklist.md`. Build is done **only** when that checklist is fully satisfied with attached test artifacts.
