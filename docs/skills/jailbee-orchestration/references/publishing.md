# Orchestration publishing

## Publishing your own staged manifests

To stage a PR manifest for your own branch, use `jailbee pr description --new`.
`jailbee pr source` is the exception, only for other refs such as an imported
child branch that you will publish separately rather than merge. It refuses
your HEAD commit (even under another ref name) or your HEAD branch; use
`--allow-same-commit` only to deliberately publish a separate pinned head.
Legacy own-branch source proposals are consumed by the host's ordinary PR
flow, pushing the tip with the staged description, not offered as a duplicate
of "container branch". The PR menu and outbox publish use the same path.

If the grant's `publish` rights cover every pending action, stage normally,
then ask the host broker to publish your own outbox file:

```bash
jailbee inbox send publish --issue a.json --wait --until done --json
jailbee inbox send publish --pr b.json --wait --until done
```

Issue kinds use `publish.issues` for the own repo/submodules, or
`publish.foreign_issues.actions` plus its repo list for foreign issues.
Project actions are separate: `publish.projects` grants actions per board
(`owner/number`), with `set` also covering `add` and `clear`; it does not grant
foreign issue rights or other boards.
Editing an existing issue or PR conversation comment is its own issue kind,
`comment_edit`; `comment` does not imply it.
Native sub-issue and "blocked by" links are the issue kinds `sub_issue` and
`dependency`; `create` does not imply them, so a create staged with
`--parent`/`--blocked-by` needs them as well.
Assignment is an issue kind too: `assign_self` covers only assigning or
unassigning the publisher's own login (so it can also unassign the host user
from issues the user claimed by hand), `assign` covers any login and implies
`assign_self`.

PR source manifests need `publish.pull_requests`; reviews/replies/descriptions
need `publish.pr_reviews` and must target bound PRs in the own repository. Editing a
submitted review comment (a `comment_edit` action) additionally needs
`publish.pr_comment_edits`, which `pr_reviews` does not imply; revoking
`pr_reviews` also revokes it. Closing or reopening a PR (a `state` action) needs
`publish.pr_state` alone: a manifest of only state actions publishes for any PR of
the own repository, bound or not (`jailbee pr state N [N ...] closed|open` stages
one manifest per PR); mixed with other actions, those keep their own rules.
Existing unbound upstream branches, default/base heads, force pushes and
foreign PRs are refused. New PRs use the default base; updates require an
authored source-PR binding, not a review-only PR/stacked label or adopted
binding. Updating a PR opened some other way remains a host step.

Use `--wait --until done` to wait for the final `done` or `failed` status,
within `--timeout` (default 30m; `none` is unlimited). Exit 0 means done, 1
means refused/failed, and 3 means timeout: inspect the inbox before retrying.
The ordinary inbox waiter can remain armed; this wait matches only its own
request and acknowledges only the matching final status, even if another
reader has already read it.

`--json` prints one JSON object instead of the request ID plus status.
The final status has a `results` array of applied issue actions in manifest
order: `index`, `kind`, `repo`, `issue` and `url`. Select `kind == "create"`
for newly created issue numbers; failed publication can still include receipts
for actions already applied. PR publications currently return an empty array.
`jailbee issue create --json` returns `{"name": "001-....json"}` for the
staged manifest, suitable for `send publish --issue`. To see what was
actually published from your container (including `uncertain` outcomes), run
`jailbee outbox sent`; with `--json` it holds the published numbers and URLs.

Plain `--wait` remains compatible and may return at `started`; then read the
later final status for the printed ref. Staging or `started` is not success.
One request runs at once. Budget is reserved for every pending action and is
never refunded on failure (only an in-lock policy refusal returns it). An uncertain result means stop and tell the human
to resolve it with `jb outbox` on the host; do not retry automatically. A
normal retry gets a new id. Without the required right, keep the manifest for
human review and give the host apply command instead.

## Pending child proposals

Pending child GitHub outbox proposals make the broker keep the child on done,
even with `keep` already configured; inspect and resolve the leftovers. A broker stop records a
pending count; an externally stopped child without that record has unknown
outbox state and is conservatively kept.

## One PR per child

For independent PRs, spawn each child with `--new --base main` (replace
`main` with the upstream base), not a fork of your work. This keeps
orchestrator commits out of the child PR. On `done`, substitute `imported_ref`
and `imported_sha` in this command to stage a new PR source and description;
do **not** merge the import:

```bash
jailbee pr source --ref REF --sha SHA --repo owner/name --body "Describe the change"
```

See the [source examples](../../jailbee-pr-review/references/manifest-schema.md#source-publication-examples).
The host publishes each with `jb pr push <orchestrator> --source-manifest
<file>`. Let `on_done: destroy` clean up after import.

For rework, spawn with `--ref refs/jailbee/from/<child>/<branch>` or a local
branch as `--ref refs/heads/<name>`, or use `--pr N`. Import the result and
stage a numbered source with `jailbee pr source --ref REF --sha SHA --repo
owner/name --pr N`. A description is optional for a numbered PR; add `--body`
or `--body-file` when replacing it. Before reusing an imported ref, publish its source manifest or preserve the commit under a
separate persistent ref and use that ref in the manifest. Staging alone does
not retain the ref; a later import can move it.
