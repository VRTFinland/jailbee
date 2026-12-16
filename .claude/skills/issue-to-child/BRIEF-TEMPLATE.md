# Child brief template

Copy everything below the line, fill in the `<...>` placeholders, and delete any bracketed alternative that does not apply. The child receives its protocol preamble on its own, so the brief carries only the work.

To splice in the issue body, write the brief in pieces: quoted heredocs for your own text, `gh issue view N --json body -q .body >> brief.txt` for the issue body.

---

For a user-only skill, put the slash command and its argument alone on line 1, not a path to the skill file. `/mattpocock-skills:implement` in prose does not authorize the child's Skill call.

```text
[Change:] /mattpocock-skills:implement GitHub issue #N

Task: <one sentence: fix GitHub issue #N — symptom / requested change>.

[Bug:] Start with `/mattpocock-skills:diagnosing-bugs`. Build the fix with the mattpocock `tdd` skill, and run `code-review` before you finish.
[Change:] Build it with `tdd`, and run `code-review` before you finish.

Choose your test seams yourself, from the existing public boundaries (<candidate seams from the investigation>). Say which ones you chose in your `done` message. Do not ask for confirmation first.

Context:
<issue body, verbatim>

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
- [Ticket-backed work:] Tickets are beads (`docs/agents/issue-tracker.md`, **Local tickets (beads)**). Claim each ticket with `bd update <id> --claim --actor "$(uname -n)"` before starting it; only you claim, then hand the ticket to a subagent, and subagents never run `bd update --claim`. When it is finished, append the commit, tests run and results with `bd update <id> --append-notes "done <sha>: ..." --actor "$(uname -n)"` and leave it `in_progress`: the orchestrator closes it at merge. For a high-context checkpoint, append the progress and next step to the ticket's notes before sending the checkpoint note, and name the ticket id in that note.
- Cap test-running worktree subagents at two. Give them targeted foreground tests with Bash `timeout: 600000`, `run_in_background: false`, no shell `&` or Monitor, and at most `-n 4`; reserve full suites and `-n auto` for the controller. A worktree that must outlive one dispatch (resume, later merge) is one you create with `git worktree add <absolute path> <pinned SHA>` and hand over by path; `isolation: "worktree"` is for one-shot work only, because the harness deletes that worktree when the subagent finishes. If a fix subagent on such a manual worktree stalls, check `git status` there and use SendMessage on the same ID with those foreground settings.

Acceptance:
- <the behavioural tests that must pass>
- As controller, run full pytest (`uv run pytest -q -n 4 -rfE`) and required e2e or gallery suites yourself, one at a time, with Bash `run_in_background` and a log under `/tmp`. End your turn; on completion read only the summary, `-rfE` details or failing test IDs. Give the log and IDs to one fix subagent for targeted foreground reruns; it may review failing gallery images. Rerun the affected full suite yourself. Also check `uv run mypy src/`, `uv run ruff check src/ tests/` and `uv run ruff format --check src/ tests/`.
- Commit any ruff fixes separately, as a `style:` commit.
- If your diff touches the browser app (`frontend/`) or the web server package (`src/jailbee/web/`), also run `make web-test` and `make web-e2e-related BASE=<your starting commit>` (review its best-effort selection) (Node comes from `stacks.node`); for a visual change (styles, tokens, primitives, gallery) also the snapshot cases for the touched area, `make web-e2e-full E2E_FILES=tests_e2e/test_gallery_snapshots.py E2E_ARGS='-k ...'`. Not the whole suite: the orchestrator runs `make web-e2e` once per batch. They must pass, and `done` names the files run and their test count.
- CHANGELOG: add a `### Fixed` entry under `## Unreleased` only for a regression against a released version. If the change completes unreleased work, fold it into that work's existing entry.
- Docs and skills under `docs/` must match the changed behaviour.

Report: when you finish, send `done` with a short summary. Include the root cause, the commits, the seams you chose and the suite result. Send `question` only if you are genuinely blocked.
Commit everything before you send `done`.
```
