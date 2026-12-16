# Issue tracker: GitHub (through the JailBee issue outbox)

Issues and specs for this repo live as GitHub issues on `VRTFinland/jailbee`.

Development happens inside JailBee containers, where `gh` is **read-only**.
Read with `gh`; every write is staged with `jailbee issue ...` into the issue
outbox and published from the host (or by an orchestrator whose grant covers
it). Never run `gh issue create|edit|comment|close|reopen` or a mutating
`gh api` call. The `jailbee-issue-management` skill has the full rules.

## Conventions

- **Read an issue**: `gh issue view <number> --json number,title,body,labels,assignees,state,comments`.
- **List issues**: `gh issue list --state open --json number,title,body,labels,comments --jq '[.[] | {number, title, body, labels: [.labels[].name], comments: [.comments[].body]}]'` with appropriate `--label` and `--state` filters.
- **Label spelling**: `gh label list --json name`.
- **Create an issue**: `jailbee issue create --title "..." --body-file PATH` (or `--body "..."` for short text).
- **Comment on an issue**: `jailbee issue comment <number> --body "..."`.
- **Apply / remove labels**: `jailbee issue labels <number> --add LABEL` / `--remove LABEL`.
- **Assign yourself**: `jailbee issue assign <number> --me` (`--unassign-me` to undo).
- **Close / reopen**: `jailbee issue state <number> closed --reason completed` / `jailbee issue state <number> open`.
- **Project board**: `jailbee issue project <number> [--project owner/number] --add`; `--set FIELD=VALUE` and `--clear FIELD` update fields, and `--remove` removes membership. An omitted board uses the committed `github.project` default.
- **Related actions**: stage them in one batch with `--batch NAME`; a create may
  set `--ref REF` and later actions in the batch target `@REF`. Submit with
  `jailbee outbox submit NAME --kind issue`.
- **Sub-issues and dependencies** are native GitHub relations:
  `jailbee issue sub-issue <parent> <child>` and
  `jailbee issue blocked-by <issue> <blocker>` (`--remove` drops a link).
  Either side may be `@REF` for a create in the same batch, and
  `jailbee issue create --parent N|@REF --blocked-by N|@REF` stages the
  create with those links as separate follow-up actions. Both issues must be
  in the same repository. Fall back to `Part of #<parent>` /
  `Blocked by: #<n>, #<n>` text at the top of the child body only when the
  native links cannot be published (another repository, no grant for the
  `sub_issue`/`dependency` kinds).

`--repo .` (the default) is this repository; never use `owner/repo` there.

## Publishing

- **Orchestrator with a grant**: if `jailbee inbox grant` covers every pending
  action, publish it yourself as the `jailbee-issue-management` skill
  describes (its publish command and how to read the final status).
- **Otherwise**: leave the manifest staged and tell the human to inspect and
  publish it on the host with `jb outbox <container>` / `jb outbox apply`.
- **Child containers never publish**; they send the exact content to the
  orchestrator.

## Local tickets (beads)

Writing a spec or tickets: ask the user to type `/to-spec` (spec from a
grilling) or `/to-tickets` (spec → tickets). Both are user-invoked
`mattpocock-skills` the agent cannot load itself; their templates and the
vertical-slice quiz live only there.

Umbrella issues and specs live on GitHub. The implementable tickets that
`/to-tickets` splits a spec into live in a shared [beads](https://github.com/gastownhall/beads)
database (`bd`, embedded mode) at `.local/beads/`, so a breakdown of a dozen
or more tickets does not flood the tracker. `.local/` is the host repo's
directory, mounted into every container of the repo, so every container and
the host see one database. `.jailbee/install.d/50-beads.sh` installs a pinned
`bd`, and `container.env` sets `BEADS_DIR` (the database, from any cwd) and
`BD_DISABLE_METRICS=1`. On the host, export both yourself, with `BEADS_DIR`
pointing at `<host checkout>/.local/beads/.beads`.
The tickets and their history live in the embedded Dolt database
(`.beads/embeddeddolt/`, backups in `.beads/backup/`). `.local/beads/.git` is
an empty repository that `bd init` created only to hold `beads.role` in its
config; `no-git-ops: true` keeps `bd` from committing there, so having no
commits is expected.

- **Model**: a spec is an `epic` bead whose external ref is `gh-<N>`, the
  spec issue. Its tickets are `parent-child` children; a blocker is a
  dependency. Review-rework and gate tickets are new children of the same epic.
- **Actor**: every write that claims or records work names the container:
  `--actor "$(uname -n)"` (the hostname is the container name). Without
  `--actor`, `bd` falls back to `git user.name`, not the container.
  Every agent in one container shares that actor, so a claim separates
  containers, not subagents: the controller (the top-level agent in a child)
  claims each ticket and assigns it to a subagent, and subagents never claim.
- **Statuses**: `open` → `in_progress` (claimed, then finished by the child,
  with notes) → `closed` (merged). Only the orchestrator closes a ticket.

| Operation | Command |
|---|---|
| Find the epic | `bd list -t epic --external-ref gh-<N>` |
| Publish the epic | `bd create "<spec title>" -t epic --external-ref gh-<N> -d "Spec: .local/superpowers/specs/<file>.md" --silent` (prints only the id) |
| Publish a ticket | `bd create "<title>" -t task --parent <epic> --body-file <ticket.md> --silent`, blockers first |
| Add a blocker | `bd dep add <ticket> --blocked-by <blocker>`, or `--deps blocked-by:<id>` on create |
| Fetch a ticket | `bd show <id>` (`--json` for the full record; `bd children <epic>` lists all) |
| Frontier | `bd ready --parent <epic>`: open tickets whose blockers are all closed |
| Claim (controller) | `bd update <id> --claim --actor "$(uname -n)"`: atomic; another actor fails with `already claimed by <actor>`, the same actor succeeds again (idempotent) |
| Resolve (child) | `bd update <id> --append-notes "done <sha>: <tests run, results, notes>" --actor "$(uname -n)"`; the ticket stays `in_progress` |
| Close at merge (orchestrator) | For each ticket the merge completes, blockers first: take it over with `bd update <id> --assignee "$(uname -n)" --if-assignee <child> --force --actor "$(uname -n)"`, then `bd close <id> --reason "merged <sha>" --actor "$(uname -n)"`. Never pass `--force` to `bd close` |

- **Frontier while working a chain**: your finished tickets stay
  `in_progress` until the orchestrator merges them, so `bd ready` does not yet
  list the tickets they block. Your next ticket is the first open one in
  `bd blocked --parent <epic>` whose remaining blockers are all your own
  finished tickets. It lists open and in-progress tickets, each with its
  blockers that are not yet closed.
- **Why close takes two steps**: `bd close` refuses a ticket whose assignee
  is not the actor (`assignee is "<child>", actor is "<you>"`) and a ticket
  with a blocker that is not closed (`cannot close blocked issue: <id> is
  blocked by [<id>]`). The `--force` on `bd update` overrides only the child's
  claim; `--if-assignee` makes the takeover fail (exit 13) if someone else
  holds the ticket. The plain `bd close` then still refuses an open blocker,
  for example one in another child or a failed rework: find out why it is
  open instead of forcing. `bd close --force` would override both refusals.
- **Never run `bd reclaim`.** A claim's lease expires five minutes after the
  claim (no one heartbeats). An expired lease does not free the ticket for
  another claimant, but `bd reclaim` would reopen every finished ticket that
  is waiting for its merge.
- **High-context checkpoint**: append the progress to the current ticket's
  notes first and name the ticket id in the checkpoint note.
- **When the spec is done**: every child closed, close the epic
  (`bd close <epic> --reason "merged <sha>"`) and the spec issue on GitHub as
  in **Publishing** above.
- **A hung `bd` blocks everyone.** Every `bd` call takes an exclusive lock on
  the database and waits for it with no timeout (about one second per call).
  A child cannot see other containers: if `bd` hangs there, send the
  orchestrator a `blocked` message. The orchestrator or the host finds the
  holder (`pgrep -ax bd` in each container of the repo and on the host) and
  kills it; a killed `bd` leaves no stale lock.
- **Version**: an older `bd` refuses a database a newer one has migrated. The
  host and every container run the version pinned in `50-beads.sh`.
- **Archive**: `.local/tickets/` holds the earlier file-based tickets, with a
  `**Status:**` line per ticket. Specs already ticketed there finish in that
  format; new specs start in beads. Do not add new specs there.

## Pull requests as a triage surface

**PRs as a request surface: no.** _(Set to `yes` if this repo treats external PRs as feature requests; `/triage` reads this flag.)_

When set to `yes`, PRs run through the same labels and states as issues: read
with `gh pr view <number> --comments` and `gh pr diff <number>`; stage writes
through the PR review outbox (`jailbee-pr-review` skill).

GitHub shares one number space across issues and PRs, so a bare `#42` may be either: resolve with `gh pr view 42` and fall back to `gh issue view 42`.

## When a skill says "publish to the issue tracker"

Stage a `jailbee issue create`, then publish it as in **Publishing** above.

## When a skill says "fetch the relevant ticket"

A spec or umbrella issue: read it as in **Read an issue** above. A ticket from
`/to-tickets`: `bd show <id>` (see **Local tickets (beads)**). An id given as a
`.local/tickets/` path is an archived ticket: read its file.

## When `/to-tickets` says "publish the tickets"

Publish them to beads as in **Local tickets (beads)** above: find or create
the epic for the spec issue, then one child per ticket in dependency order,
then the blockers. Not GitHub issues, and not `.local/tickets/`.

## Wayfinding operations

Used by `/wayfinder`. The **map** is a single issue with **child** issues as tickets.

- **Map**: a single issue labelled `wayfinder:map`, holding the Notes / Decisions-so-far / Fog body.
- **Child ticket**: an issue with `Part of #<map>` at the top of its body, listed in a task list in the map body. Labels: `wayfinder:<type>` (`research`/`prototype`/`grilling`/`task`).
- **Blocking**: a `Blocked by: #<n>, #<n>` line at the top of the child body. A ticket is unblocked when every blocker is closed.
- **Frontier query**: list the map's open children (`gh issue list --state open`, scoped to the map's task list), drop any with an open blocker or an assignee; first in map order wins.
- **Claim**: `jailbee issue assign <n> --me`, the session's first write.
- **Resolve**: `jailbee issue comment <n> --body "<answer>"`, then `jailbee issue state <n> closed`, then append a context pointer (gist + link) to the map's Decisions-so-far.

Labels cannot be published by the orchestrator grant, so `wayfinder:*` labels
are staged for the human (and the labels themselves must first exist in the
repo — creating them is a host step).
