<script setup lang="ts">
import {computed} from 'vue'
import {busyContainer, useDashboard} from '../dashboard'
import {useContainerRowGestures, type RowSelectionGesture} from '../composables/useContainerRowGestures'
import type {ColumnHead, ContainerRow} from '../protocol'
import ContainerActions from './ContainerActions.vue'
import BusyPill from './ui/BusyPill.vue'
import ListCell from './ui/ListCell.vue'
import Icon from './ui/Icon.vue'
import StatusMenu from './StatusMenu.vue'

const props = defineProps<{
    row: ContainerRow; prefix: string; columns: ColumnHead[]; cellIndices: number[]; context: boolean
    selectionEnabled: boolean; selecting: boolean; selected: boolean; cursor?: boolean; docked?: boolean
}>()
const warnings = computed(() => props.row.card?.warnings?.map(warning => warning.label).join(' · '))
const dashboard = useDashboard()
const busy = computed(() => dashboard ? busyContainer(dashboard.state, props.row.name) : null)
const emit = defineEmits<{select: [gesture: RowSelectionGesture]; cursor: []; open: []; showDetails: [section?: string]; shortcut: [kind: 'outbox' | 'orchestration']}>()
function dockedClick(event: MouseEvent, section?: string) {
    if (props.docked && !event.defaultPrevented && event.button === 0 && !event.metaKey && !event.ctrlKey && !event.shiftKey && !event.altKey) {
        event.preventDefault()
        emit('showDetails', section)
        return true
    }
    return false
}
const {actionOpen, actionPoint, selectClick, beginPress, movePress, cancelPress, contextMenu} = useContainerRowGestures(props, gesture => emit('select', gesture), true)
function rowClick(event: MouseEvent) {
    const target = event.target as Element
    if (target.closest('.actions-cell')) return
    if (selectClick(event)) return
    if (target.closest('a, button, input')) return
    emit('cursor')
}
</script>

<template>
    <tr class="container-row" :class="{selected, cursor}" :data-container="row.name" :data-context="context || undefined"
        @click.capture="rowClick" @dblclick="!($event.target as Element).closest('.actions-cell, a:not([data-row-link]), button') && emit('open')" @pointerdown.capture="beginPress" @pointermove="movePress" @pointerup="cancelPress"
        @pointercancel="cancelPress" @pointerleave="cancelPress" @contextmenu="contextMenu">
        <td v-for="(column, index) in columns" :key="column.name" :class="{'identity-cell': column.name === 'name', 'agent-cell': column.name === 'agent' || column.name === 'agent_compact'}">
            <div v-if="column.name === 'name'" class="name-cell" :style="{'--depth': row.depth}">
                <span v-if="selecting" class="selection-mark" role="img" :aria-label="selected ? 'Selected' : 'Not selected'">{{ selected ? '✓' : '' }}</span>
                <span v-if="row.depth > 0" class="tree-mark" aria-hidden="true">└</span>
                <router-link v-slot="{href, navigate}" custom :to="{name: 'container', params: {name: row.name}}"><a class="ui-focus-ring" data-row-link :title="row.name" :href="href" @click="dockedClick($event) || navigate($event)">{{ row.cells[cellIndices[index]] }}</a></router-link>
                <span v-if="warnings" class="name-warning" role="img" :aria-label="warnings" :title="warnings"><Icon name="warning" size="small" /></span>
                <BusyPill v-if="row.create_phase || busy" :label="row.create_phase ? `Creating · ${row.create_phase}` : busy!" />
            </div>
            <ListCell v-else :column="column.name" :text="row.cells[cellIndices[index]]" :row="row" :prefix="prefix" section-links :shortcuts="!!dashboard" @section="(section, event) => dockedClick(event, section)" @shortcut="emit('shortcut', $event)">
                <template v-if="dashboard && !dashboard.state.actionsDisabled" #state="{status}">
                    <StatusMenu :name="row.name" :status="status" :icon-only="status.status === 'running'" />
                </template>
            </ListCell>
        </td>
        <td class="actions-cell">
            <div class="row-actions"><ContainerActions v-model:open="actionOpen" :name="row.name" :pointer="actionPoint" :summary="{row, prefix}" /></div>
        </td>
    </tr>
</template>

<style scoped>
td { height: var(--md-space-32); padding-inline: var(--md-space-8); border-bottom: 1px solid var(--md-hairline); white-space: pre; font-family: var(--md-font-mono); font-size: var(--md-type-body-small-size); }
.identity-cell { position: sticky; inset-inline-start: 0; z-index: var(--md-layer-raised); background: var(--md-surface); }
.container-row:hover, .container-row:hover .identity-cell { background: var(--md-surface-container); }
.container-row.cursor td::after { content: ''; position: absolute; inset: 0; border-block: var(--md-focus-ring-width) solid var(--md-primary); pointer-events: none; }
.container-row.cursor td:not(.identity-cell) { position: relative; }
.container-row.cursor td:first-child::after { border-inline-start: var(--md-focus-ring-width) solid var(--md-primary); }
.container-row.cursor td:last-child::after { border-inline-end: var(--md-focus-ring-width) solid var(--md-primary); }
.container-row.selected, .container-row.selected .identity-cell { background: var(--md-primary-container); }
.container-row[data-context] td { border-bottom-style: dashed; }
.name-cell { max-inline-size: calc(var(--md-target-min) * 4); display: flex; align-items: center; gap: var(--md-space-4); padding-inline-start: calc(var(--depth) * var(--md-space-12)); }
.name-cell a { min-inline-size: 0; overflow: hidden; text-overflow: ellipsis; color: var(--md-primary); text-decoration: none; }
.name-cell a:hover { text-decoration: underline; }
.tree-mark { color: var(--md-on-surface-variant); }
.name-warning { flex: none; display: inline-flex; color: var(--md-indicator-negative); background: var(--md-indicator-surface); }
.selection-mark { flex: none; display: grid; place-items: center; width: var(--md-icon-small); height: var(--md-icon-small); border: 1px solid var(--md-outline); border-radius: var(--md-shape-extra-small); }
.selected .selection-mark { background: var(--md-primary); color: var(--md-on-primary); }
.agent-cell { width: calc(var(--md-target-min) * 3); max-width: calc(var(--md-target-min) * 3); }
.actions-cell { width: var(--md-target-min); padding-inline: 0; }
/* Reserve the full target before the server delivers the action menu. */
.row-actions { display: grid; place-items: center; min-height: var(--md-target-min); }
td:first-child { padding-inline-start: var(--list-gutter, var(--md-space-16)); }
.actions-cell { padding-inline-end: var(--list-gutter, var(--md-space-16)); }
</style>
