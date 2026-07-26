# Ready to post

The branch is **already pushed** to your fork. Everything below is paste-ready.

---

## 1. Open the PR (one click)

https://github.com/Priivacy-ai/spec-kitty/compare/main...saisharan0103:spec-kitty:fix/unsafe-mission-slug-envelope?expand=1

**Title:**

```
fix(orchestrator-api): return the error envelope for unsafe --mission slugs
```

**Body:** paste from `outbox/pr_body.md`

---

## 2. Apology comments — post these FIRST, before the PR

Short, plain, no filler.

### vllm-project/vllm-omni #5123 — maintainer asked "any updates?"

```
Sorry for the delay, and thanks for the ping.

Honestly: I had automation running that posted my earlier comment, and it
promised a PR it was never able to deliver. That's on me — I've turned it off.

Please treat this as unclaimed so it isn't sitting blocked on me.
```

### nvaccess/nvda #20548 — maintainer is annoyed; withdraw, no PR

```
Fair, and sorry for the noise. That comment came from automation I was
running, and it was surface-level as you said. I've switched it off and
I'll withdraw from this issue.
```

### vllm-project/vllm-ascend — #12345, #12627, #12693, #12725

Same text on each (they're flagged `/wait-feedback` waiting on you):

```
Withdrawing from this one — sorry for the noise. My earlier comment came
from automation I was running and I can't follow through on it. Please
don't hold the issue up on my account.
```

---

## 3. After the PR is open — comment on both spec-kitty issues

Replace `<PR>` with the real number.

### Priivacy-ai/spec-kitty #2879

```
Thanks for the quick triage — your root-cause call was spot on.

Opened #<PR> covering both this and #2878, since they share the same
`assert_safe_path_segment` → unhandled `ValueError` cause. It adds the
missing `ValueError` arm at both call sites plus 6 regression tests; the
traversal guard itself is untouched.

One open question in the PR: #2879 suggested a new `INVALID_MISSION` code,
but I used the existing `USAGE_ERROR` for orchestrator-api to avoid widening
the versioned contract. Easy to switch if you'd rather have the new code.

Disclosure per CONTRIBUTING: written with AI assistance, verified locally
against the repro steps and the test suite.
```

### Priivacy-ai/spec-kitty #2878

```
Covered by #<PR> along with #2879 — same root cause, so I fixed both call
sites in one change. `next` now reports an unsafe slug as a clean typed
error instead of a traceback, in both JSON and human modes.

Disclosure per CONTRIBUTING: written with AI assistance, verified locally.
```

---

## Why the disclosure line stays

spec-kitty's `CONTRIBUTING.md` requires it in writing:

> "If you are using **any kind of AI assistance** to contribute to Spec Kitty,
> it must be disclosed in the pull request or issue... **Failure to disclose
> this is first and foremost rude** to the human operators on the other end."

They welcome AI-assisted contributions — they just require it stated. Omitting
it on a repo that mandates it is the one move that could genuinely damage your
standing there, especially with 807 prior undisclosed comments in your history.
The other repos' comments say "automation," which is plain and true.
