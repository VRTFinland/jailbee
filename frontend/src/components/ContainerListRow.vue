<script setup lang="ts">
import {computed} from 'vue'
import Menu from './ui/Menu.vue'
import {looseLabel, mountLabel} from './ui/exceptions'
import {unknownConflicts} from './ui/card/cardFormat'
import {actionMenuEntries, flatMenuItems} from './ui/menuTree'
import {containerName} from '../containerNames'
import {busyContainer, useDashboard} from '../dashboard'
import {useContainerRowGestures, type RowSelectionGesture} from '../composables/useContainerRowGestures'
import type {ActionMenuGroup, ActionMenuItem, ColumnHead, ContainerRow, DisplayMode} from '../protocol'
import ContainerActions from './ContainerActions.vue'
import ListCell from './ui/ListCell.vue'
import Icon from './ui/Icon.vue'
import StatusMenu from './StatusMenu.vue'

const props = defineProps<{
    row: ContainerRow; prefix: string; columns: ColumnHead[]; displayModes?: Record<string, DisplayMode>; context: boolean; draggedColumn?: string
    selectionEnabled: boolean; selecting: boolean; selected: boolean; cursor?: boolean; docked?: boolean
    /** The row in the tab order (roving tabindex): the cursor row, or the first row without one. */
    tabStop?: boolean
    /** Merge-target mode: this row cannot take the merge. */
    ineligible?: boolean
}>()
const unknown = computed(() => props.row.card ? unknownConflicts(props.row.card) : null)
const warnings = computed(() => [...props.row.card?.warnings?.map(warning => warning.label) ?? [], unknown.value].filter(Boolean).join(' · '))
/** Nothing to warn about, only something that was not read. */
const onlyUnknown = computed(() => !props.row.card?.warnings?.length)
const dashboard = useDashboard()
const busy = computed(() => dashboard ? busyContainer(dashboard.state, props.row.name) : null)
const label = computed(() => containerName(dashboard?.state.view, props.row.name))
const networkActions = computed(() => dashboard?.state.actionMenus[props.row.name]?.find(
    (entry): entry is ActionMenuGroup => 'items' in entry && entry.icon === 'network',
)?.items ?? [])
const networkItems = computed(() => actionMenuEntries(networkActions.value, dashboard?.state.menuSections))
function selectNetwork(id: string) {
    const item = flatMenuItems(networkActions.value).find(entry => entry.id === id)
    if (item) emit('network', item)
}
function editor(column: string) {
    if (!dashboard || props.selecting) return undefined
    if (column === 'mounts') return 'mounts'
    if (networkItems.value.length && (column === 'network' || column === 'loose_until')) return 'network'
}
function networkLabel(column: string) {
    return `${column === 'loose_until' ? 'Loose network' : 'Network'} for ${label.value}`
}
function editorDescription(column: string, text: string) {
    const exceptions = props.row.card?.exceptions
    if (!exceptions) return text?.trim() || undefined
    if (column === 'mounts') return exceptions.mounts.map(mount => mountLabel(mount, props.row.card?.exceptions)).join('; ') || 'No mounts'
    const network = exceptions.loose ? `Network loose, ${looseLabel(exceptions)}` : 'Network strict'
    return exceptions.egress.length ? `${network}; ${exceptions.egress.length} extra egress entries` : network
}
const emit = defineEmits<{select: [gesture: RowSelectionGesture]; cursor: []; open: []; showDetails: [section?: string]; shortcut: [kind: 'outbox' | 'orchestration']; mounts: []; network: [item: ActionMenuItem]}>()
function dockedClick(event: MouseEvent, section?: string) {
    if (props.docked && !event.defaultPrevented && event.button === 0 && !event.metaKey && !event.ctrlKey && !event.shiftKey && !event.altKey) {
        event.preventDefault()
        focusRow((event.target as Element).closest('tr'))
        emit('showDetails', section)
        return true
    }
    return false
}
const {actionOpen, actionPoint, selectClick, beginPress, movePress, cancelPress, contextMenu} = useContainerRowGestures(props, gesture => emit("select", gesture), {pointerMenu: true})
function rowClick(event: MouseEvent) {
    const target = event.target as Element
    if (target.closest('.actions-cell') || selectClick(event)) return
    if (target.closest('.editor-cell, a, button, input')) return
    focusRow(event.currentTarget as HTMLElement)
    emit('cursor')
    if (event.button === 0 && !event.metaKey && !event.ctrlKey && !event.shiftKey && !event.altKey) emit('showDetails')
}
// Focus follows the cursor, so a later arrow key starts from this row, not from an inner link.
let pointerFocus = false
function focusRow(row: HTMLElement | null) {
    pointerFocus = true
    row?.focus({preventScroll: true})
    pointerFocus = false
}
/** Tabbing into the list makes the focused row the cursor; a click sets it itself. */
function rowFocus(event: FocusEvent) {
    if (!pointerFocus && event.target === event.currentTarget && !props.cursor) emit('cursor')
}
</script>

<template>
    <tr class="container-row" :class="{selected, cursor, ineligible}" :aria-disabled="ineligible || undefined" :data-container="row.name" :data-context="context || undefined" :tabindex="tabStop ? 0 : -1"
        @click.capture="rowClick" @focus="rowFocus" @dblclick="!($event.target as Element).closest('.actions-cell, a:not([data-row-link]), button') && emit('open')" @pointerdown.capture="beginPress" @pointermove="movePress" @pointerup="cancelPress"
        @pointercancel="cancelPress" @pointerleave="cancelPress" @contextmenu="contextMenu">
        <td v-for="(column, index) in columns" :key="column.name" :class="{'identity-cell': column.name === 'name', 'dragging-column': draggedColumn === column.name, 'editor-cell': editor(column.name)}">
            <div v-if="column.name === 'name'" class="name-cell" :style="{'--depth': row.depth}">
                <span v-if="selecting" class="selection-mark" role="img" :aria-label="selected ? 'Selected' : 'Not selected'">{{ selected ? '✓' : '' }}</span>
                <span v-if="row.depth > 0" class="tree-mark" aria-hidden="true">└</span>
                <router-link v-slot="{href, navigate}" custom :to="{name: 'container', params: {name: row.name}}"><a class="ui-focus-ring" data-row-link :title="row.name" :href="href" @click="dockedClick($event) || navigate($event)">{{ row.cells[index] }}</a></router-link>
                <span v-if="warnings" class="name-warning" :data-unknown="onlyUnknown || undefined" role="img" :aria-label="warnings" :title="warnings"><Icon :name="onlyUnknown ? 'question' : 'warning'" size="small" /></span>
            </div>
            <button v-else-if="editor(column.name) === 'mounts'" type="button" class="cell-editor ui-focus-ring" :aria-label="`Mounts for ${label}`" :aria-description="editorDescription(column.name, row.cells[index])" @click.stop="emit('mounts')">
                <ListCell :column="column.name" :text="row.cells[index]" :row="row" exception-display-only />
            </button>
            <Menu v-else-if="editor(column.name) === 'network'" :label="networkLabel(column.name)" :items="networkItems" viewport-anchor @select="selectNetwork">
                <template #trigger>
                    <button type="button" class="cell-editor ui-focus-ring" :aria-label="networkLabel(column.name)" :aria-description="editorDescription(column.name, row.cells[index])">
                        <ListCell :column="column.name" :text="row.cells[index]" :row="row" exception-display-only />
                    </button>
                </template>
            </Menu>
            <ListCell v-else :column="column.name" :text="row.cells[index]" :row="row" :prefix="prefix" :busy-label="busy" :display-mode="displayModes?.[column.name]" section-links :shortcuts="!!dashboard" @section="(section, event) => dockedClick(event, section)" @shortcut="emit('shortcut', $event)">
                <template v-if="dashboard && !dashboard.state.actionsDisabled" #state="{status}">
                    <StatusMenu :name="row.name" :status="status" icon-only />
                </template>
            </ListCell>
        </td>
        <td class="table-spacer" aria-hidden="true" />
        <td class="actions-cell">
            <div class="row-actions"><ContainerActions v-model:open="actionOpen" :name="row.name" :pointer="actionPoint" :summary="{row, prefix}" /></div>
        </td>
    </tr>
</template>

<style scoped>
td { height: var(--md-space-32); padding-inline: var(--md-space-8); border-bottom: 1px solid var(--md-hairline); white-space: pre; font-family: var(--md-font-mono); font-size: var(--md-type-body-small-size); }
.dragging-column { opacity: var(--md-column-drag-opacity); }
.identity-cell { position: sticky; inset-inline-start: 0; z-index: var(--md-layer-raised); background: var(--md-surface); }
/* The cursor ring marks the focused row: focus only ever rests on the cursor row. */
.container-row:focus { outline: none; }
.container-row:hover, .container-row:hover .identity-cell { background: var(--md-surface-container); }
.container-row.cursor td::after { content: ''; position: absolute; inset: 0; border-block: var(--md-focus-ring-width) solid var(--md-primary); pointer-events: none; }
.container-row.cursor td:not(.identity-cell) { position: relative; }
.container-row.cursor td:first-child::after { border-inline-start: var(--md-focus-ring-width) solid var(--md-primary); }
.container-row.cursor td:last-child::after { border-inline-end: var(--md-focus-ring-width) solid var(--md-primary); }
.container-row.ineligible > td { opacity: var(--md-disabled-content-opacity); }
.container-row.selected, .container-row.selected .identity-cell { background: var(--md-primary-container); }
.container-row[data-context] td { border-bottom-style: dashed; }
.name-cell { max-inline-size: calc(var(--md-target-min) * 4); display: flex; align-items: center; gap: var(--md-space-4); padding-inline-start: calc(var(--depth) * var(--md-space-12)); }
.name-cell a { min-inline-size: 0; overflow: hidden; text-overflow: ellipsis; color: var(--md-primary); text-decoration: none; }
.name-cell a:hover { text-decoration: underline; }
.tree-mark { color: var(--md-on-surface-variant); }
.name-warning { flex: none; display: inline-flex; color: var(--md-indicator-negative); background: var(--md-indicator-surface); }
.name-warning[data-unknown] { background: none; color: var(--md-on-surface-variant); }
.selection-mark { flex: none; display: grid; place-items: center; width: var(--md-icon-small); height: var(--md-icon-small); border: 1px solid var(--md-outline); border-radius: var(--md-shape-extra-small); }
.selected .selection-mark { background: var(--md-primary); color: var(--md-on-primary); }
.table-spacer { padding: 0; }
.actions-cell { width: var(--md-target-min); padding-inline: 0; }
.editor-cell { position: relative; padding-inline: 0; }
.cell-editor { display: block; width: 100%; min-height: var(--md-space-32); padding: 0 var(--md-space-8); border: 0; background: transparent; color: inherit; font: inherit; text-align: start; white-space: inherit; cursor: pointer; }
.cell-editor::before { content: ''; position: absolute; inset: 0; }
.cell-editor:hover { background: var(--md-surface-container-high); }
/* Reserve the full target before the server delivers the action menu. */
.row-actions { display: grid; place-items: center; min-height: var(--md-target-min); }
td:first-child { padding-inline-start: var(--list-gutter, var(--md-space-16)); }
.actions-cell { padding-inline-end: var(--list-gutter, var(--md-space-16)); }
</style>
