<script setup lang="ts">
import {computed} from "vue"
import {useDashboard} from "../../../dashboard"
import ContainerActions from "../../ContainerActions.vue"
import BusyPill from "../BusyPill.vue"
import CardTarget from "../CardTarget.vue"
import Icon from "../Icon.vue"
import Menu from "../Menu.vue"
import Spinner from "../Spinner.vue"
import StatusChip from "../StatusChip.vue"
import {lifecycleEntries, type MenuItem} from "../menuTree"
import {containerStatus} from "../status"
import CardAgent from "./CardAgent.vue"
import {splitName} from "./cardFormat"
import {lines, quickTarget, useCard} from "./cardContext"
import {stateLabel} from "./cardSessions"

/** The container's phase, its name (the link to the container), its agents and its menu. */
defineProps<{
    selecting?: boolean; selected?: boolean; childMarker?: boolean; includeAncestors?: boolean; reader?: boolean; hideActions?: boolean
    resetPosition?: () => void; cardSizeAction?: {item: MenuItem; run: () => void}
}>()
const menuOpen = defineModel<boolean>("menuOpen", {default: false})
const dashboard = useDashboard()
const {row, sessions, containerRoute, workLabel, quick, openQuick, navigated} = useCard()

const status = computed(() => containerStatus(row.value))
const lifecycle = computed(() => lifecycleEntries(dashboard?.state.actionMenus[row.value.name] ?? []))
/** As the card's own menu: an action chosen in a menu's card closes that menu, reading its choices does not. */
function runLifecycle(id: string) {
    dashboard?.runMenuItem(id)
    navigated()
}
/** Work in progress takes the phase's place and leads to its live output: the container's own job, else a command run from a dashboard. */
const operation = computed(() => {
    const job = row.value.job?.failed ? null : row.value.job
    if (!workLabel.value && !job) return null
    const kind = job?.kind ? job.kind[0]!.toUpperCase() + job.kind.slice(1) : ""
    const label = workLabel.value || [kind || job?.label, job?.phase].filter(Boolean).join(" · ")
    const facts = lines(kind && `Operation: ${kind}`, job?.phase && `Phase: ${job.phase}`)
    const log = job && quick("job-log")
    if (log) { const target = quickTarget(log, "Open the live output"); return {label, target, hint: lines(facts, target.hint), open: () => openQuick("job-log")} }
    const entry = dashboard?.state.actionEntries.find(entry => !entry.finished && entry.state === "running" && entry.target.split(", ").includes(row.value.name))
    return entry ? {label, target: {action: true}, hint: lines(facts, "Open the live output"), open: () => { dashboard!.openToast(entry.entry_id); navigated() }}
        : {label, target: {}, hint: facts, open: () => {}}
})
const name = computed(() => splitName(row.value.short_name))
/** The full name and the relations the fixed layout has no room for. */
const nameHint = computed(() => [row.value.name, row.value.orchestrator && "Orchestrator",
    row.value.child && `Child of ${row.value.child.orchestrator_short_name}`,
    row.value.child && [`State: ${row.value.child.state}`, row.value.child.runner && `Runner: ${row.value.child.runner}`].filter(Boolean).join(" · "),
    workLabel.value].filter(Boolean).join("\n"))
</script>

<template>
    <div class="fixed-header">
        <span class="leading">
            <span v-if="selecting || selected" class="selection-mark" :data-selection-mark="selected ? 'checked' : 'empty'" aria-hidden="true">{{ selected ? '✓' : '' }}</span>
            <span v-else class="phase">
                <CardTarget v-if="operation" class="center" :label="operation.label" v-bind="operation.target" :hint="operation.hint" reading data-phase-target data-operation @activate="operation.open()"><Spinner /></CardTarget>
                <Menu v-else-if="lifecycle.length" class="phase-menu" :label="`Lifecycle of ${row.short_name}`" :items="lifecycle" @select="runLifecycle">
                    <template #trigger><CardTarget action class="center" :label="`${status.label ?? status.status}, lifecycle of ${row.short_name}`" hint="Start, stop and other lifecycle actions" data-phase-target data-status-menu><StatusChip v-bind="status" icon-only :title="undefined" /></CardTarget></template>
                </Menu>
                <CardTarget v-else class="center" :label="status.label ?? status.status" data-phase-target><StatusChip v-bind="status" icon-only :title="undefined" /></CardTarget>
            </span>
        </span>
        <CardTarget class="title" underline :to="containerRoute" :label="row.short_name" :hint="nameHint"
            :description="[nameHint, status.label ?? status.status, ...sessions.map(stateLabel)].filter(Boolean).join('\n')" :aria-current="selected ? 'true' : undefined" data-card-name @activate="navigated()">
            <span class="title-lines">
                <span class="heading">
                    <span v-if="row.orchestrator" class="role helm" data-role-icon aria-hidden="true">⎈</span>
                    <span v-else-if="childMarker && row.child" class="role" data-role-icon aria-hidden="true"><Icon name="child" size="small" /></span>
                    <span class="name fixed-name"><span>{{ name[0] }}</span><span v-if="name[1]">{{ name[1] }}</span></span>
                </span>
                <span v-if="workLabel" class="work"><BusyPill :label="workLabel" compact /></span>
            </span>
        </CardTarget>
        <span class="header-end">
            <CardAgent class="agents" :reader="reader" />
            <slot name="controls" />
            <span v-if="!hideActions" class="menu">
                <ContainerActions :name="row.name" hide-progress :include-ancestors="includeAncestors" :viewport-anchor="reader" :reset-position="resetPosition" :card-size-action="cardSizeAction" v-model:open="menuOpen" @select="navigated()">
                    <template #trigger="{label}"><CardTarget action class="center" data-row-menu :label="label" hint="Context menu (Ctrl+K / Cmd+K)"><Icon name="more-horiz" /></CardTarget></template>
                </ContainerActions>
            </span>
        </span>
    </div>
</template>

<style scoped>
.fixed-header { display: grid; grid-template-columns: subgrid; }
.leading { position: relative; z-index: var(--md-layer-raised); display: grid; place-items: center; }
.phase, .phase-menu { display: grid; width: min(var(--card-control, var(--md-space-24)), 26cqi); height: 100%; min-width: 0; }
/* The cell takes the press: the chip has a long-press label of its own. */
.phase :deep(.status-chip) { pointer-events: none; padding: 0; border: 0; background: transparent; color: inherit; }
.center { justify-content: center; }
.title { font: var(--md-type-title-small-weight) var(--md-type-title-small-size) / var(--md-type-title-small-line-height) var(--md-font-mono); white-space: nowrap; }
.title-lines { display: grid; grid-template-rows: minmax(0, 1fr) auto minmax(0, 1fr); min-width: 0; max-width: 100%; height: 100%; }
/* Exactly the letters, whatever icon stands before them, so a line fits below. */
.heading { grid-row: 2; height: 1.15em; line-height: 1.15; display: flex; align-items: center; gap: var(--md-space-4); min-width: 0; }
/* Below the name, which keeps its place while work comes and goes. */
.work { grid-row: 3; display: inline-flex; align-items: flex-start; min-width: 0; height: 0; line-height: 1; }
.role { display: inline-flex; flex: none; color: var(--md-on-surface-variant); }
.helm { color: var(--md-primary); }
.name { display: flex; min-width: 0; overflow: hidden; }
.name > span:first-child { min-width: 0; overflow: hidden; text-overflow: ellipsis; }
.name > span:nth-child(2) { flex: none; max-width: 78%; overflow: hidden; text-overflow: ellipsis; }
.header-end { display: flex; gap: var(--md-container-card-inset); min-width: 0; }
/* One width whatever the agents do, so neither the name nor the menu moves. */
.agents { flex: none; width: min(var(--md-container-card-agent), 26cqi); }
/* One row for the trigger; the actions' closed views leave empty anchors behind it. */
.menu { display: grid; grid-template-rows: minmax(0, 1fr); grid-auto-rows: 0; flex: none; width: min(var(--card-header), 26cqi); }
.menu :deep(span:has([data-row-menu])) { display: grid; }
.selection-mark { display: grid; place-items: center; width: var(--md-icon-medium); height: var(--md-icon-medium); border: var(--md-focus-ring-width) solid var(--md-outline); border-radius: var(--md-shape-full); background: var(--md-surface-container-lowest); }
.selection-mark[data-selection-mark="checked"] { color: var(--md-on-primary); background: var(--md-primary); border-color: var(--md-primary); }
</style>
