<script setup lang="ts">
// The orchestration grant editor (#208): the terminal dashboard's
// Orchestration picker as a form. The server sends the rows it may show
// (`orchestration_editor.editor_view`) and builds, checks and runs the
// `jailbee orchestrate` command for each change; every change is a shared
// action-queue entry, so the terminal dashboard sees it too. One change runs
// at a time, as in the terminal; the rows reload when it finishes and on each
// new front page, so a grant made here turns into the editor in place.
import {computed, onBeforeUnmount, reactive, ref, watch} from 'vue'
import {useDashboard} from '../dashboard'
import {containerName} from '../containerNames'
import type {CheckpointAction, CheckpointRow, CheckpointTarget, GrantEdit, OrchestrationEditor} from '../protocol'
import Button from './ui/Button.vue'
import Field from './ui/Field.vue'
import ListRow from './ui/ListRow.vue'
import Select from './ui/Select.vue'
import StaleNotice from './ui/StaleNotice.vue'
import Switch from './ui/Switch.vue'

const props = defineProps<{name: string}>()
const dashboard = useDashboard()
const editor = ref<OrchestrationEditor | null>(null)
const error = ref<string | null>(null)
const loading = ref(false)
/** The change being sent or run: its label, and its queue entry once started. */
const pending = ref<{label: string; entry: number | null; slow: boolean} | null>(null)
/** Counts the edits and releases: a reply of an edit already released is ignored. */
let editToken = 0
/** The front-page `seq` seen when the pending edit went slow; a later one releases it. */
let slowSeq: number | undefined
const failure = ref<string | null>(null)
const confirmRevoke = ref(false)
const confirmReplace = ref<string | null>(null)
// Typed values; each is taken from the editor again unless the user has changed it.
const drafts = reactive({limit: '', egress: '', rate: '', foreign: '', board: '', profile: '', adopt: '', release: ''})
const dirty = reactive<Record<string, boolean>>({})
let cancel = () => {}

function sync(view: OrchestrationEditor | null): void {
    const grant = view?.grant
    const values: Record<string, string> = {
        limit: grant ? String(grant.limit) : '',
        egress: grant?.egress.join(', ') ?? '',
        rate: grant ? String(grant.publish.rate.value) : '',
        foreign: grant?.publish.foreign?.text ?? '',
        board: grant?.publish.projects?.default_board ?? '',
        adopt: view?.adopt[0]?.name ?? '',
        release: view?.release[0]?.name ?? '',
    }
    for (const [key, value] of Object.entries(values)) if (!dirty[key]) (drafts as Record<string, string>)[key] = value
}

function load(): void {
    cancel()
    if (!dashboard) return
    if (dashboard.state.actionsDisabled) {
        editor.value = null
        error.value = 'Orchestration unavailable: commands disabled'
        return
    }
    loading.value = editor.value === null
    cancel = dashboard.actionView('orchestration', props.name, reply => {
        loading.value = false
        error.value = reply.error
        editor.value = reply.editor ?? null
        sync(editor.value)
    })
}

function edit(changed: GrantEdit, label: string, fields: string[] = []): void {
    if (!dashboard || busy.value) return
    failure.value = null
    const token = ++editToken
    pending.value = {label, entry: null, slow: false}
    const onSlow = () => {
        if (token !== editToken || !pending.value) return
        pending.value.slow = true
        slowSeq = dashboard.state.view?.seq
    }
    void dashboard.editOrchestration(props.name, changed, onSlow).then(reply => {
        if (token !== editToken) return
        if ('reason' in reply) {
            pending.value = null
            failure.value = reply.reason
            return
        }
        for (const field of fields) dirty[field] = false
        if (pending.value) pending.value.entry = reply.entryId
    })
}

// A slow edit stays pending until its reply; the next front page releases it (the server runs one
// grant change per container at a time), and the editor is read again by the watch below.
watch(() => dashboard?.state.view?.seq, seq => {
    if (!pending.value?.slow || pending.value.entry !== null || seq === slowSeq) return
    editToken++
    pending.value = null
})
const entry = computed(() => pending.value?.entry == null ? undefined
    : dashboard?.state.actionEntries.find(e => e.entry_id === pending.value!.entry))
watch(() => entry.value?.finished, finished => {
    if (!finished || !entry.value) return
    const done = entry.value
    if (done.status !== 0) failure.value = done.refused || done.error || `${pending.value?.label ?? 'The change'} failed; its log is in the notifications.`
    pending.value = null
    load()
})
const row = computed(() => dashboard?.state.view?.repos.flatMap(r => r.containers).find(c => c.name === props.name))
watch([() => props.name, () => dashboard?.state.connected, () => dashboard?.state.actionsDisabled,
    () => dashboard?.state.view?.seq, () => row.value?.orchestrator, () => row.value?.child_count], load, {immediate: true})
onBeforeUnmount(() => cancel())

/** Nothing may be changed: a change is running, or the state is not current. */
const busy = computed(() => pending.value !== null || !!dashboard?.mutationsBlocked)
const grant = computed(() => editor.value?.grant ?? null)
const publish = computed(() => grant.value?.publish ?? null)

function number(text: string): number | null {
    return /^\d+$/.test(text.trim()) ? Number(text.trim()) : null
}
const limitError = computed(() => {
    const n = number(drafts.limit)
    return n !== null && n >= 1 && n <= 64 ? undefined : 'A whole number from 1 to 64'
})
const rateError = computed(() => {
    const n = number(drafts.rate)
    if (n === null || n < 1 || n > 500) return 'A whole number from 1 to 500'
    if (publish.value && n > publish.value.rate.value && !publish.value.rate.can_raise) return 'Raising the publish rate needs manual publish permission in this session'
    return undefined
})
const profileError = computed(() => drafts.profile && !/^[a-z][a-z0-9-]*$/.test(drafts.profile) ? 'Lowercase letters, digits and dashes, starting with a letter' : undefined)

function hosts(text: string): string[] {
    return text.replace(/,/g, ' ').split(/\s+/).filter(Boolean)
}
function toggleIssue(kind: string, on: boolean): void {
    const held = publish.value?.issues?.filter(k => k.on).map(k => k.name) ?? []
    const items = on ? [...held, kind] : held.filter(k => k !== kind)
    edit({kind: 'publish_issues', items}, `Publish issue ${kind}`)
}
function toggleBoardAction(board: string, action: string, on: boolean): void {
    const held = publish.value?.projects?.boards.find(b => b.board === board)?.actions.filter(a => a.on).map(a => a.name) ?? []
    edit({kind: 'publish_project', name: board, items: on ? [...held, action] : held.filter(a => a !== action)}, `Project ${board} ${action}`)
}
const runnerValue = (agent: string | null | undefined, profile?: string | null, model?: string | null) => agent ? `${agent}:${profile ?? ''}:${model ?? ''}` : 'inherit'
const runnerOptions = computed(() => grant.value?.runner.choices.map(c => ({value: runnerValue(c.agent, c.profile, c.model), label: c.label})) ?? [])
const runnerCurrent = computed(() => {
    const current = grant.value?.runner.current
    if (!current) return 'inherit'
    const choice = grant.value?.runner.choices.find(c => c.agent && [c.agent, c.profile, c.model].filter(Boolean).join(' ') === current)
    return choice ? runnerValue(choice.agent, choice.profile, choice.model) : ''
})
function setRunner(value: string): void {
    if (value === runnerCurrent.value) return
    const choice = grant.value?.runner.choices.find(c => runnerValue(c.agent, c.profile, c.model) === value)
    if (!choice) return
    edit(choice.agent ? {kind: 'runner', agent: choice.agent, profile: choice.profile ?? null, model: choice.model ?? null} : {kind: 'runner'}, 'Default runner')
}
const checkpointTargets = {children: 'Child checkpoints', self: 'Self-checkpoint'} as const
const checkpointActions: CheckpointAction[] = ['fresh', 'compact', 'none', 'off']
function checkpointOptions(row: CheckpointRow) {
    return [{value: 'inherit', label: `Inherit (${row.default})`}, ...checkpointActions.map(value => ({value, label: value}))]
}
function checkpointHelp(row: CheckpointRow): string {
    return `Effective: ${row.effective} (${row.source === 'override' ? 'override' : 'repo default'})`
}
function setCheckpoint(target: CheckpointTarget, value: string): void {
    const row = editor.value?.checkpoint?.[target]
    const action = value === 'inherit' ? null : checkpointActions.find(action => action === value)
    if (!row || action === undefined || action === row.override) return
    edit({kind: 'checkpoint', name: target, checkpoint: action}, checkpointTargets[target])
}
function saveProfile(): void {
    const name = drafts.profile.trim()
    if (!name || profileError.value) return
    if (editor.value?.existing_profiles?.includes(name) && confirmReplace.value !== name) {
        confirmReplace.value = name
        return
    }
    const force = confirmReplace.value === name
    confirmReplace.value = null
    edit({kind: 'save_profile', name, force}, `Save profile ${name}`, ['profile'])
}
function typed(field: string): void { dirty[field] = true }
</script>

<template>
    <section class="orchestration" :aria-busy="pending !== null || loading || undefined" :aria-label="`Orchestration for ${containerName(dashboard?.state.view, name)}`">
        <p v-if="loading" role="status">Loading orchestration…</p>
        <p v-else-if="error" role="alert">{{ error }}</p>
        <template v-else-if="editor">
            <ul v-if="editor.detail.length" class="detail" aria-label="Current grant">
                <li v-for="(line, index) in editor.detail" :key="index">{{ line }}</li>
            </ul>
            <p v-if="pending" role="status" class="status">{{ pending.label }}: {{ pending.slow && pending.entry === null ? 'still running…' : pending.entry === null ? 'sending…' : 'running…' }}</p>
            <p v-if="failure" role="alert" class="failure">{{ failure }}</p>
            <p v-if="!editor.editable && editor.unavailable" class="note">Grant edits unavailable: {{ editor.unavailable }}</p>

            <div v-if="!editor.granted && editor.editable" class="actions">
                <Button v-for="profile in editor.profiles" :key="profile" :disabled="busy" @click="edit({kind: 'grant', name: profile}, `Grant profile ${profile}`)">Grant profile '{{ profile }}'</Button>
                <Button variant="primary" :disabled="busy" @click="edit({kind: 'grant'}, 'Grant orchestration')">Grant with defaults</Button>
            </div>

            <template v-if="editor.checkpoint">
                <h3>Context checkpoints</h3>
                <Select v-for="(row, target) in editor.checkpoint" :key="target"
                    :model-value="row.override ?? 'inherit'" :label="checkpointTargets[target]"
                    :help="checkpointHelp(row)" :options="checkpointOptions(row)" :disabled="busy || !editor.editable"
                    @update:model-value="value => setCheckpoint(target, value)" />
            </template>

            <template v-if="grant">
                <form class="inline" @submit.prevent="!limitError && edit({kind: 'limit', value: Number(drafts.limit)}, 'Children limit', ['limit'])">
                    <Field v-model="drafts.limit" label="Children limit" :error="limitError" inputmode="numeric" @input="typed('limit')" />
                    <Button type="submit" :disabled="busy || !!limitError || Number(drafts.limit) === grant.limit">Set</Button>
                </form>

                <h3>Allowed operations</h3>
                <ul class="rows">
                    <ListRow v-for="op in grant.operations" :key="op.name" :title="`Allow ${op.name}`">
                        <template #trailing><Switch :model-value="op.on" :label="`Allow ${op.name}`" :disabled="busy" @update:model-value="on => edit({kind: 'operation', name: op.name, on}, `Allow ${op.name}`)" /></template>
                    </ListRow>
                </ul>

                <h3>Children's rights</h3>
                <ul class="rows">
                    <ListRow v-if="grant.loose" title="Children may be loose">
                        <template #trailing><Switch :model-value="grant.loose.on" label="Children may be loose" :disabled="busy" @update:model-value="on => edit({kind: 'loose', on}, 'Children may be loose')" /></template>
                    </ListRow>
                    <ListRow v-for="mount in grant.mounts" :key="mount.name" :title="`Grant mount ${mount.name}`">
                        <template #trailing><Switch :model-value="mount.on" :label="`Grant mount ${mount.name}`" :disabled="busy" @update:model-value="on => edit({kind: 'mount', name: mount.name, on}, `Grant mount ${mount.name}`)" /></template>
                    </ListRow>
                </ul>
                <form class="inline" @submit.prevent="edit({kind: 'egress', items: hosts(drafts.egress)}, 'Egress for children', ['egress'])">
                    <Field v-model="drafts.egress" label="Egress for children" help="Comma or space separated; empty clears" @input="typed('egress')" />
                    <Button type="submit" :disabled="busy">Set</Button>
                </form>
                <Select :model-value="runnerCurrent" label="Default runner" :help="grant.runner.label" :options="runnerOptions" :disabled="busy" @update:model-value="setRunner" />

                <h3>Publish rights</h3>
                <ul class="rows">
                    <ListRow v-for="kind in publish?.issues ?? []" :key="kind.name" :title="`Publish issue ${kind.name}`" :secondary="kind.implied ? 'On through assign' : undefined">
                        <template #trailing><Switch :model-value="kind.on || !!kind.implied" :label="`Publish issue ${kind.name}`" :disabled="busy || !!kind.implied" @update:model-value="on => toggleIssue(kind.name, on)" /></template>
                    </ListRow>
                    <ListRow v-if="publish?.prs" title="Publish PRs">
                        <template #trailing><Switch :model-value="publish.prs.on" label="Publish PRs" :disabled="busy" @update:model-value="on => edit({kind: 'publish_prs', on}, 'Publish PRs')" /></template>
                    </ListRow>
                    <ListRow v-if="publish?.pr_reviews" title="Publish PR reviews">
                        <template #trailing><Switch :model-value="publish.pr_reviews.on" label="Publish PR reviews" :disabled="busy" @update:model-value="on => edit({kind: 'publish_pr_reviews', on}, 'Publish PR reviews')" /></template>
                    </ListRow>
                    <ListRow v-if="publish?.pr_comment_edits" title="Publish PR comment edits">
                        <template #trailing><Switch :model-value="publish.pr_comment_edits.on" label="Publish PR comment edits" :disabled="busy" @update:model-value="on => edit({kind: 'publish_pr_comment_edits', on}, 'Publish PR comment edits')" /></template>
                    </ListRow>
                </ul>
                <template v-if="publish?.projects">
                    <h4>Project boards</h4>
                    <ul class="rows">
                        <ListRow v-for="board in publish.projects.boards" :key="board.board" :title="board.board" wrap>
                            <div class="board-actions">
                                <label v-for="action in board.actions" :key="action.name" class="board-action">
                                    <Switch :model-value="action.on || !!action.implied" :label="`Project ${board.board} ${action.name}`" :disabled="busy || !!action.implied" @update:model-value="on => toggleBoardAction(board.board, action.name, on)" />{{ action.name }}
                                </label>
                            </div>
                            <template #trailing><Button variant="text" :disabled="busy" @click="edit({kind: 'publish_project', name: board.board, items: []}, `Remove board ${board.board}`)">Remove board</Button></template>
                        </ListRow>
                    </ul>
                    <form v-if="publish.projects.can_add" class="inline" @submit.prevent="drafts.board.trim() && edit({kind: 'publish_project', name: drafts.board.trim(), items: ['set']}, `Add board ${drafts.board.trim()}`, ['board'])">
                        <Field v-model="drafts.board" label="Add project board" help="owner/number" @input="typed('board')" />
                        <Button type="submit" :disabled="busy || !drafts.board.trim()">Add</Button>
                    </form>
                </template>
                <form v-if="publish?.foreign" class="inline" @submit.prevent="edit({kind: 'publish_foreign', text: drafts.foreign}, 'Publish foreign issues', ['foreign'])">
                    <Field v-model="drafts.foreign" label="Foreign issue rights" help="owner/name, …: kind, …; * for any repo; empty clears" @input="typed('foreign')" />
                    <Button type="submit" :disabled="busy">Set</Button>
                </form>
                <form class="inline" @submit.prevent="!rateError && edit({kind: 'publish_rate', value: Number(drafts.rate)}, 'Publish rate', ['rate'])">
                    <Field v-model="drafts.rate" label="Publish actions per hour" :error="rateError" inputmode="numeric" @input="typed('rate')" />
                    <Button type="submit" :disabled="busy || !!rateError || Number(drafts.rate) === publish?.rate.value">Set</Button>
                </form>

                <div v-if="editor.profiles.length" class="actions">
                    <Button v-for="profile in editor.profiles" :key="profile" :disabled="busy" @click="edit({kind: 'grant', name: profile}, `Re-apply profile ${profile}`)">Re-apply profile '{{ profile }}'</Button>
                </div>
            </template>

            <template v-if="editor.granted && (editor.save_profile || editor.adopt.length || editor.release.length || editor.revoke)">
                <h3>Grant</h3>
                <form v-if="editor.save_profile" class="inline" @submit.prevent="saveProfile">
                    <Field v-model="drafts.profile" label="Save as profile" :error="profileError" @input="typed('profile'); confirmReplace = null" />
                    <Button type="submit" :disabled="busy || !drafts.profile.trim() || !!profileError">{{ confirmReplace ? `Replace '${confirmReplace}'` : 'Save' }}</Button>
                </form>
                <form v-if="editor.adopt.length" class="inline" @submit.prevent="drafts.adopt && edit({kind: 'adopt', name: drafts.adopt}, `Adopt ${drafts.adopt}`, ['adopt'])">
                    <Select v-model="drafts.adopt" label="Adopt container" :options="editor.adopt.map(c => ({value: c.name, label: c.label}))" @update:model-value="typed('adopt')" />
                    <Button type="submit" :disabled="busy || !drafts.adopt">Adopt</Button>
                </form>
                <form v-if="editor.release.length" class="inline" @submit.prevent="drafts.release && edit({kind: 'release', name: drafts.release}, `Release ${drafts.release}`, ['release'])">
                    <Select v-model="drafts.release" label="Release child" :options="editor.release.map(c => ({value: c.name, label: c.label}))" @update:model-value="typed('release')" />
                    <Button type="submit" :disabled="busy || !drafts.release">Release</Button>
                </form>
                <div v-if="editor.revoke" class="actions">
                    <template v-if="confirmRevoke">
                        <span>Revoke orchestration for '{{ editor.display_name }}'?</span>
                        <Button variant="text" @click="confirmRevoke = false">No</Button>
                        <Button variant="danger" :disabled="busy" @click="confirmRevoke = false; edit({kind: 'revoke'}, 'Revoke orchestration')">Yes, revoke</Button>
                    </template>
                    <Button v-else variant="danger" :disabled="busy" @click="confirmRevoke = true">Revoke…</Button>
                </div>
            </template>
        </template>
        <StaleNotice v-if="dashboard?.staleReason" role="status" :reason="dashboard.staleReason" />
    </section>
</template>

<style scoped>
.orchestration { display: grid; gap: var(--md-space-12); }
.orchestration p { margin: 0; overflow-wrap: anywhere; }
.detail { list-style: none; margin: 0; padding: 0; color: var(--md-on-surface-variant); font-size: var(--md-type-body-small-size); }
.failure { color: var(--md-error); }
.note { color: var(--md-on-surface-variant); }
h3, h4 { margin: var(--md-space-8) 0 0; font-size: var(--md-type-title-small-size); }
.rows { list-style: none; margin: 0; padding: 0; }
.inline { display: grid; grid-template-columns: 1fr auto; gap: var(--md-space-8); align-items: start; }
.inline > :last-child { margin-top: var(--md-space-24); }
.actions { display: flex; flex-wrap: wrap; gap: var(--md-space-8); align-items: center; }
.board-actions { display: flex; flex-wrap: wrap; gap: var(--md-space-12); }
.board-action { display: inline-flex; align-items: center; gap: var(--md-space-4); }
</style>
