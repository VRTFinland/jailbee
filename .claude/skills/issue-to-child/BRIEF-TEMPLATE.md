# Child brief template

Copy everything below the line, fill in the `<...>` placeholders, and delete any bracketed alternative that does not apply. The child receives its protocol preamble on its own, so the brief carries only the work.

To splice in the issue body, write the brief in pieces: quoted heredocs for your own text, `gh issue view N --json body -q .body >> brief.txt` for the issue body.

---

`/mattpocock-skills:implement` is user-only: the child may run it only when the command stands alone at the start of a line, so it goes on line 1. Mid-sentence, the child's Skill tool refuses it.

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

Acceptance:
- <the behavioural tests that must pass>
- As controller, run full pytest (`uv run pytest -q -n 4 -rfE`), e2e and gallery suites yourself, one at a time, with Bash `run_in_background` and a log under `/tmp`. End your turn; on completion read only the summary or failing test IDs. Give the log and IDs to one fix subagent for targeted foreground reruns. Also check `uv run mypy src/`, `uv run ruff check src/ tests/` and `uv run ruff format --check src/ tests/`.
- Delegate implementation and merges; after code-review use one fix subagent for all findings.
- Commit any ruff fixes separately, as a `style:` commit.
- If your diff touches the browser app (`frontend/`) or the web server package (`src/jailbee/web/`), also run `make web-test` and the e2e files related to the change, `make web-e2e E2E_FILES="tests_e2e/test_x.py ..."` (Node comes from `stacks.node`); for a visual change (styles, tokens, primitives, gallery) also the snapshot cases for the touched area, `make web-e2e-full E2E_FILES=tests_e2e/test_gallery_snapshots.py E2E_ARGS='-k ...'`. Not the whole suite: the orchestrator runs `make web-e2e` once per batch. They must pass, and `done` names the files run and their test count.
- CHANGELOG: add a `### Fixed` entry under `## Unreleased` only for a regression against a released version. If the change completes unreleased work, fold it into that work's existing entry.
- Docs and skills under `docs/` must match the changed behaviour.

Report: when you finish, send `done` with a short summary. Include the root cause, the commits, the seams you chose and the suite result. Send `question` only if you are genuinely blocked.
Commit everything before you send `done`.
```
