# PR Draft Description

**Status:** M2 local proposal input. This document does not authorize a GitHub
PR or an issue comment.

## Goal

Produce a concise, evidence-first title and body for a locally prepared pull
request proposal. Repository conventions may guide tone and structure, but no
global opening, headings, word band, closing line, or promise is required.

## Available facts

- issue title and URL;
- verified diagnosis or reproduction evidence;
- files and bounded diff summary;
- baseline and patched validation results; and
- repository playbook conventions.

## Required behavior

1. State only claims supported by the supplied facts.
2. Describe the smallest changed behavior and the validation actually run.
3. Do not invent maintainer approval, issue closure, CI status, or timelines.
4. Do not promise that a PR will be opened; M2 creates a local proposal only.
5. Return strict JSON with `title` and `body` strings.

```json
{
  "title": "<repository-appropriate factual title>",
  "body": "<brief evidence-backed proposal description>"
}
```

## Deterministic checks

- title and body are non-empty;
- evidence, scope, validation, policy, and duplication checks remain separate
  deterministic gates; and
- an independent style reviewer is introduced in M3, not emulated by fixed
  wording rules here.

## Delivery boundary

The resulting text is stored in an `action_proposals` record with an evidence
bundle and shadow policy version. It cannot reach GitHub until the Public Action
Gateway, hard reviewers, freshness re-read, idempotency handling, and later
approval gates exist.
