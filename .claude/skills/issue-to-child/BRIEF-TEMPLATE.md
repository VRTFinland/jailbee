# Child brief template

Copy everything below the line, fill in the `<...>` placeholders, and delete any bracketed alternative that does not apply. The child receives its protocol preamble on its own, so the brief carries only the work.

To splice in the issue body, write the brief in pieces: quoted heredocs for your own text, `gh issue view N --json body -q .body >> brief.txt` for the issue body.

---

For a user-only skill, put the slash command and its argument alone on line 1, not a path to the skill file. `/mattpocock-skills:implement` in prose does not authorize the child's Skill call.

```text
[Change:] /mattpocock-skills:implement GitHub issue #N
[Review rework:] /mattpocock-skills:implement beads ticket <rework-id>

Task: <one sentence: fix GitHub issue #N — symptom / requested change. For review rework: correct the accepted findings on it>.

[Bug:] Start with `/mattpocock-skills:diagnosing-bugs`. Build the fix with the mattpocock `tdd` skill, and run `code-review` before you finish.
[Change, Review rework:] Build it with `tdd`, and run `code-review` before you finish.

Choose your test seams yourself, from the existing public boundaries (<candidate seams from the investigation>). Say which ones you chose in your `done` message. Do not ask for confirmation first.

Context:
<issue body, verbatim. For review rework: the ticket's findings, and the issue or spec they are measured against>

Investigation (check every claim against the tree; the code wins over this summary):
- <file:line — what happens there>
- <existing tests>
[Hypotheses, if the cause is unconfirmed:]
- A. <likely cause, and where to fix it>
- B. <alternative, and how to rule it out>

Design (decided): <the decisions made with the user. Leave this line out if there were none.>
Out of scope: <work explicitly left for later>

[Bug:] Acceptance step 1, before any fix: a tight, deterministic test that goes red on this bug. It must reach the bug through <seam>. In `done`, say which hypothesis it confirmed.

Child workflow:
- Delegate exploration, implementation and merges; ask each subagent for at most 15 lines. After `code-review`, use one implementer subagent for all accepted findings.
- [Spec:] Use an exploration subagent and a merger subagent for finished tickets. Build with `tdd` and run `code-review` before finishing.
- [Ticket-backed work:] Tickets are beads (`docs/agents/issue-tracker.md`, **Local tickets (beads)**). Claim each ticket with `bd update <id> --claim --actor "$(uname -n)"` before starting it; only you claim, then hand the ticket to a subagent, and subagents never run `bd update --claim`. When it is finished, append the commit, tests run and results with `bd update <id> --append-notes "done <sha>: ..." --actor "$(uname -n)"` and leave it `in_progress`: the orchestrator closes it at merge. For a high-context checkpoint, append the progress and next step to the ticket's notes before sending the checkpoint text, and name the ticket id in that text.
- Cap test-running worktree subagents at two. Give them targeted foreground tests with Bash `timeout: 600000`, `run_in_background: false`, no shell `&` or Monitor; reserve full suites and worker auto-sizing for the controller. A worktree that must outlive one dispatch (resume, later merge) is one you create with `git worktree add <absolute path> <pinned SHA>` and hand over by path; `isolation: "worktree"` is for one-shot work only, because the harness deletes that worktree when the subagent finishes. If a fix subagent on such a manual worktree stalls, check `git status` there and use SendMessage on the same ID with those foreground settings.

Acceptance:
- <the behavioural tests that must pass>
- [Original implementation:] As controller, run `make check` and the applicable browser checks in `CLAUDE.md` (see **Testing** for input scope and `BASE=<your starting commit>`).
- [Review rework:] As controller, run the checks that cover the corrections; these replace the final full suite that the `implement` skill asks for and the single-change browser run in `CLAUDE.md` (**Testing**):
  - the regression tests for each finding, and the test files of the modules you changed;
  - lint, formatting and types for each stack you changed: the Ruff and mypy commands of `make check` for Python, the `lint:styles` and `typecheck` scripts in `frontend/package.json` for the browser app;
  - the browser tests (Vitest and e2e) the corrections affect, with affected gallery snapshots when `CLAUDE.md` (**Testing**) calls for them;
  - [Gate failure:] the failed check with its original selection, under comparable settings: <command, selection, worker count, timing scale, log>. This run is yours even when it is a merged-batch check, and due even when the corrections are broad (one run counts if the checks below already include that exact selection and settings); the orchestrator still clears the gate on the merged tree.
  When the corrections are broad or you cannot bound what they affect, run the original-implementation checks (`make check` and the applicable browser checks in `CLAUDE.md`) in place of the regression-test, lint and browser items above. Say in `done` which scope you chose and why.
- Run long commands yourself, one at a time with the Make targets' worker auto-sizing, Bash `run_in_background` and logs under `/tmp`. End your turn; on completion read the summary and failing test IDs first. Give the log and IDs to one fix subagent for targeted foreground reruns. Report failures and rerun only the affected checks yourself; a failed check must pass with its original selection under comparable settings.
- Commit mechanical Ruff fixes separately, as a `style:` commit.
- Leave the merged-batch browser gate to the orchestrator. Report the browser test files and counts you ran in `done`.
- CHANGELOG: add a `### Fixed` entry under `## Unreleased` only for a regression against a released version. If the change completes unreleased work, fold it into that work's existing entry.
- Docs and skills under `docs/` must match the changed behaviour.

Report: when you finish, send `done` with a short summary. Include the root cause, the commits, the seams you chose and the suite result. Send `question` only if you are genuinely blocked.
Commit everything before you send `done`.
```
