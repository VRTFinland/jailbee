---
name: feature-to-child
description: Build a feature from a GitHub issue in an orchestrator container — grill, spec, tickets, one child implements, review, rework, gate, close.
disable-model-invocation: true
---

# Feature to child

You are the orchestrator, and the `jailbee-orchestration` skill covers the protocol: grants, `send spawn`, the inbox, imports and publishing. This skill is the order of work for a multi-ticket feature. For a single bug or a small change, use `issue-to-child`.

Steps marked **user command** run a skill that is user-only (`disable-model-invocation`). The Skill tool refuses it, so pause and ask the user to type it. Do not reproduce its workflow by hand.

Keep steps 1–4 in one context window: the grilling, spec and tickets build on the same thinking.

## 1. Read the issue and survey

Read the issue with `gh issue view N --repo VRTFinland/jailbee --json title,body,comments`. Send one Explore subagent (sonnet) to map the code the feature touches: modules, `file:line`, existing tests, prior art for the same kind of action.

**Done when** you can name every module the feature crosses.

## 2. Grill

Run `grilling` here, in prose, in rounds. Give each question a recommended answer.

**Done when** the frontier is empty and the user confirms the design. Security boundaries (what data crosses from host to container, what a grant covers) are explicit decisions, not defaults.

## 3. Spec — user command

Ask the user to run `/mattpocock-skills:to-spec`. It writes `.local/superpowers/specs/YYYY-MM-DD-<topic>-design.md` and publishes the spec as a GitHub issue through the outbox. Commit inside `.local/superpowers/`.

**Done when** the spec file is committed and its issue number is known.

## 4. Tickets — user command

Ask the user to run `/mattpocock-skills:to-tickets`. The tickets go to beads: an epic with external ref `gh-<spec-issue>` and one child per ticket, as **Local tickets (beads)** in `docs/agents/issue-tracker.md` describes.

**Done when** every ticket is a child of the epic with its blockers, and `bd ready --parent <epic>` lists the first ones. A planning-only
container stops here; do not offer children. Merge fix branches into the planning
branch and report their hashes; implementation is handed off separately.

## 5. Brief and spawn

Write the brief to the scratchpad, never the work tree. **Line 1 is the bare command and its argument, alone:**

```text
/mattpocock-skills:implement-spec .local/superpowers/specs/<spec>.md

Task: implement spec #<spec-issue> (requested in #N) — all tickets of beads epic <epic> (`bd children <epic>`).
Design (decided): <the grilling decisions that bound the work, especially security boundaries>
<Child workflow, Acceptance, Report and commit lines from ../issue-to-child/BRIEF-TEMPLATE.md; keep the Spec, Ticket-backed work and Original implementation bullets>
```

For a high-context restart, ask the child to append its progress to the
current ticket's notes and name the ticket id in the checkpoint text. After the
checkpoint, start a fresh `--agent-only` session without `--resume`; point the new
brief at that ticket id and any review notes.

The harness allows a child's Skill call for a user-only skill only when the command starts a line of the user message. Mid-sentence or in backticks, the child's Skill tool refuses it and the child stops to ask. The broker's preamble goes before the brief; that is fine.

Use one implement-spec child for the entire ticket chain, with no size cap.
Query `jailbee agent models` and `jailbee inbox runners` and follow the same
effective model policy and explicit session guidance as `issue-to-child`.
Spawn a fork child with `--file <brief> --wait --until done`, branch
`feat/issue-N-<slug>`, and the runner selected from current model policy. Use
the default destroy policy unless the user asks to keep it. Receive its messages as
[Work the inbox](../../../docs/skills/jailbee-orchestration/SKILL.md#work-the-inbox)
in `jailbee-orchestration` describes.

With several children in parallel, reserve each child's version numbers in its
brief (next web protocol, schema and state protocol numbers, in planned merge
order) so parallel bumps do not collide; the numbering points are listed in step 6.

**Done when** the spawn reads `is ready; agent is alive` and the monitor,
or the fallback that section describes, is running.

If the child asks why it cannot run the command, the brief is wrong. Fix line 1 and relaunch:

```bash
jailbee inbox send stop --child <child> --wait
jailbee inbox send restart --child <child> --file <fixed brief> --wait --until done
```

A restart refused "is running" right after the stop reported done: retry it once.

The codex runner sometimes emits an empty tool call. It retries by itself; ignore it.

## 6. Review and merge

On an interim-looking `done`, check `jailbee inbox status --child C` before merging. On `done`, send an independent Opus review subagent the imported ref's diff and the
spec path, without your conclusions. Ask for verified failure scenarios and
whether tests fail under mutations of the behaviour, especially security and safety checks. Resolve accepted findings
in a fresh-session child from the imported ref, review its corrected import,
then merge; avoid redundant equivalent code-review. Clean up any child kept on purpose.

Version numbers that parallel children bump, and what follows each one when a
merge renumbers it:

- Web protocol: `PROTOCOL_VERSION` in `src/jailbee/web/protocol.py` and
  `frontend/src/protocol.ts` (keep both history comments), the assertion in
  `tests/test_web_protocol_version.py`; then regenerate
  `frontend/src/test-data/protocol-samples.json` with `uv run python -m tests.web_samples`.
- Database: `CURRENT_SCHEMA_VERSION` and the `_MIGRATIONS` map in
  `src/jailbee/db/__init__.py` (one `_migrate_to_vN` per step, each keeping its
  own child's changes); grep `tests/` for the literal number.
- State service: `PROTOCOL` in `src/jailbee/state_service/protocol.py` and
  `tests/test_state_protocol.py`.

After each merge, close every ticket it completes, blockers first: `bd update <id> --assignee "$(uname -n)" --if-assignee <child> --force --actor "$(uname -n)"`, then `bd close <id> --reason "merged <sha>" --actor "$(uname -n)"`, never `bd close --force`. If the close refuses an open blocker, find out why it is open (see `docs/agents/issue-tracker.md`).

**Done when** every finding is accepted, rejected with a reason, or turned into a follow-up issue, and the user has decided any finding that changes the design.

## 7. Rework

Write accepted findings as one more child of the epic (`bd create "Review rework" -t task --parent <epic> --body-file <findings.md> --silent`). Spawn a fresh-session child from the imported ref (or merged HEAD if already merged), whose brief line 1 is:

```text
/mattpocock-skills:implement beads ticket <rework-id>
```

Fill in the rest from the [shared brief template](../issue-to-child/BRIEF-TEMPLATE.md),
keeping its Review rework and Ticket-backed work alternatives. Review the
corrected import before merging, as in step 6.

**Done when** the rework is merged.

## 8. Gate the merged tree

Run `make check` yourself on the final merged tree. Start the browser gate
as soon as its inputs are merged, without waiting for unrelated work:

1. Compare the batch's starting SHA with the merged changes. Use the
   [browser inputs in CLAUDE.md](../../../CLAUDE.md#testing): web CI path
   filters are the minimum, not a complete list of dependencies. If any inputs
   changed, run `make web-test` and `make web-e2e`; record the tested SHA for
   each command. For visual changes or changes to gallery capture or comparison,
   also run the affected snapshots:
   `make web-e2e-full E2E_FILES=tests_e2e/test_gallery_snapshots.py E2E_ARGS='-k ...'`.
2. Overlap independent work (such as reviewing unrelated imports) when
   resources allow. Keep browser targets sequential per checkout: they share
   npm and build output. Test a stable checkout at the recorded SHA; defer
   merges into that checkout until its runs finish. Use the Make targets'
   automatic worker sizing.
3. Compare each tested SHA with final HEAD using the same input rule as
   step 1. Reuse a passing result if its inputs are unchanged; rerun only
   checks whose inputs changed in later merges. An up-to-date, unfiltered
   `make web-e2e-full` run covers both tiers; a filtered run covers only
   the cases it selected.

Background long commands with separate `/tmp` logs and yield to completion
notifications. Read the summary and failing test IDs first. Keep the failed
run's log and record its selection, worker count and timing scale. For an
untouched test, run it alone to diagnose the failure; if it passes, report the
intermittent failure with its node ID and log. Send failures that need a fix
to a gate child: write the failure to a ticket and brief the child as in
[step 7](#7-rework) (omit `--parent` when there is no epic), keeping the
template's Gate failure line. Then review and merge its import. Rerun only the affected
checks: a failed check must pass with its original test selection under
comparable settings. An isolated pass does not clear the gate.
Do not edit code directly except merge conflicts.

**Done when** `make check` and every required browser check have passed and
still cover the final inputs.

## 9. Close issues

1. Close the epic (`bd close <epic> --reason "merged <sha>"`) once every child is closed. Stage a comment and close for the spec issue and the original issue as one batch, and publish it (see `issue-to-child` step 8). Name any check that needs the host, such as a live GitHub call, in the comment.
2. Publish follow-up issues the review or grilling produced.
3. Stage a PR manifest only if the user asks.

**Done when** both issues are closed and any requested PR manifest is staged.

## 10. Wrap up

1. Check that `jailbee inbox children` holds only children kept on purpose, and that no suite or waiter processes are left running.
2. Check that `jailbee inbox ls` is empty: read every handled message by id (`jailbee inbox read <id>`) and clear success acks with `jailbee inbox read --ok-statuses`. A message left unread is re-announced to the next session in this container as if new.
3. Report the outcome and the host commands still owed (manifests, live checks).
4. Ask the user to run `/mattpocock-skills:retro` (**user command**) in this session, before clearing.
