# What happens when you run this

A short story of the app, end to end. No code, no jargon — just what each thing does and where it shows up.

---

## 1. What this thing actually is

It's a robot that contributes to open-source projects on GitHub for you.
It picks healthy projects, finds small fixable issues, writes the fix, opens a Pull Request from your fork, and tracks whether anyone merges it.

You sit back and watch a dashboard. It does the work.

---

## 2. The moment you press "go"

You start two things on your machine:

- **The brain** (backend) — wakes up and connects to the local database
- **The face** (frontend) — opens in your browser

A worker process also starts in the background. That's the one that does the slow work — talking to GitHub, talking to AI, running tests. The brain just gives orders; the worker carries them out.

You land on a **Dashboard** page. Empty at first.

---

## 3. The hunt — finding repos worth helping

The robot needs targets. It looks at GitHub and asks:

- Is this project alive? (recent commits, active maintainers)
- Do they actually merge outside contributions?
- Is the code small enough to understand?
- How long do PRs usually take to merge here?

Each repo gets a **health score**. Anything below a cutoff is ignored.

You see this on the **Repos** page (the list) and the **Scores** page (the rankings).

---

## 4. The pick — choosing one issue

For a healthy repo, the robot reads its open issues and asks:

- Is this small? (a typo, a doc fix, a clean bug)
- Can I reproduce the problem locally?
- Am I confident I understand it?

If confidence is too low → it walks away silently. No PR, no comment, no noise.
If confidence is high → it claims the issue and starts working.

You see candidates on the **Issues** page.

---

## 5. The work — actually writing the fix

The robot:

1. Clones the project into a workspace folder on your disk
2. Reproduces the bug locally (so it knows what "fixed" looks like)
3. Asks an AI code agent (Codex) to write the patch
4. Runs the project's own tests against the patch
5. If tests fail → tries again, or gives up cleanly
6. If tests pass → moves on

This whole sequence is one **Run**. You can watch it live on the **Run Detail** page — every step, every log line, in real time.

---

## 6. The submission — opening the PR

When the patch is good:

1. The robot pushes the fix to **your personal fork** of the project (never directly to the original)
2. It opens a Pull Request from your fork → the original project
3. It writes a clean PR description explaining what and why

You now have a PR on GitHub under your name. The robot did all the typing.

You see it on the **PRs** page.

---

## 7. The wait — watching what humans do

After the PR is open, the robot keeps an eye on it:

- Did a maintainer comment? It logs that.
- Did the PR get merged? Win.
- Did it get closed without merging? Logged as a loss.
- Is it just sitting there? It waits a sensible amount of time (based on how fast that project usually merges things), then gives up gracefully.

You see all this on the **Activity** page — a running diary of what happened where.

---

## 8. The learning — getting smarter over time

Every win, loss, and timeout feeds back into the robot's strategy:

- "Projects of type X merge my PRs more often"
- "Issues with label Y are easier than I thought"
- "Maintainer Z always wants tests added"

Next time it picks targets, those patterns shift the rankings.

You see the current strategy on the **Strategy** page.

---

## 9. Where you fit in

Mostly, nowhere. That's the point.

But the **Settings** page lets you:

- Plug in your GitHub token + AI keys
- Change how aggressive the robot is
- Pause it, resume it, kill a run

---

## 10. Where the app lives on your machine

- **Code** lives in the project folder you cloned
- **Database** is a single file under `data/` (SQLite)
- **Cloned repos** the robot is working on live under `workspace/`
- **Logs** are in the database; the UI streams them live

Nothing leaves your machine except: API calls to GitHub, API calls to OpenAI/Codex, and the PRs themselves.

---

## TL;DR in one paragraph

You start the app. It scans GitHub for good projects, picks a small fixable issue, writes a fix using AI, runs the project's tests on it, pushes to your fork, opens a Pull Request, then watches what happens. It learns from every outcome and gets better at picking next time. You watch all of this on a web dashboard.
