# Child services

## Selecting startup services

Spawn and restart may also name `--autostart-profile NAME` to select the repo's
startup stages; this is separate from the runner's LiteLLM `--profile`.
For light children, use `send spawn --autostart-profile none --wait` to select
no configured repository stages or profile services while leaving the generated
`agents` stage in effect. An explicit `--services` selection still overrides
the profile's service set. Alternatively, use `send spawn --services web --wait`
or `send restart --child C --services web` to select those services and their
dependencies. `--services ''` selects no services; omission on spawn uses the
profile or all, while omission on restart retains the child's explicit service
selection. Nonservice stages still follow the selected profile.
On restart, `--autostart-profile none` alone preserves explicit services. Use
`send restart --child C --autostart-profile none --services ''` for a light
child with no services. The broker has no `--reset-services` option, so an
existing explicit selection cannot be cleared back to the profile default.
Prepare runs once per service/container and
cannot exceed the
child's stored rights. Ordinary containers are bounded by creation-time approved
elevation (legacy containers use host-effective declarations). Re-assessment is
needed to widen it; an accepted host or orchestrator refresh can update it. Live profile
switches defer unprepared elevated services and their dependents until restart.
Do not combine with `--agent-only`.

## Refreshing a child's services

After `update --merge` changes dependencies or migrations, or the child asks, use
`jailbee inbox send refresh --child C --services db,web --wait`. The `refresh`
operation is required; on the host add it to an old grant with
`jb orchestrate grant ORCHESTRATOR --allow refresh`; a bare grant preserves old
operations. Final status gives per-service outcomes. Accepted child-edited commands run only
within the grant and repository cap. Elevated refresh pauses an idle agent and
resumes the same session after restoration, even on ordinary prepare failure.
Unknown session or agent state, insufficient rights, a busy child, background
commands other than inbox waiters, or foreign
live agents cause refusal. Use `--force` only after the child says its work is
paused or stopped; never interrupt a working child. Host `--yes` only consents
 to foreign agents, not force. Restricted SSH cannot run host refresh.
If the final status is missing and execution is uncertain, inspect manually before
retrying; prepare may have run. If restoration is unconfirmed, resume is withheld;
follow the network and mount recovery commands. If supervision registration fails, resume is also
withheld and service outcomes remain available. After restoring safety, use
`jailbee inbox send restart --child C --agent-only --resume SESSION --text 'Continue your task.'`.
