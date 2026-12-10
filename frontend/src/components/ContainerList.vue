<script setup lang="ts">
import {computed, onBeforeUnmount, onMounted, ref, watch, nextTick} from 'vue'
import type {ColumnHead, DisplayMode, RepoRow} from '../protocol'
import ContainerListRow from './ContainerListRow.vue'
import ColumnChooser from './ColumnChooser.vue'
import {useDashboard} from '../dashboard'
import OutboxDialog from './OutboxDialog.vue'
import OrchestrationDialog from './OrchestrationDialog.vue'
import type {RowSelectionGesture} from '../composables/useContainerRowGestures'
import {useContextActions} from '../composables/contextActions'
import ContextActionViews from './ContextActionViews.vue'
import {useMediaQuery} from '../composables/usePhoneWidth'
import Menu from './ui/Menu.vue'
import IconButton from './ui/IconButton.vue'
import type {MenuEntry} from './ui/menuTree'

const dashboard = useDashboard()
const actions = useContextActions()
function openMounts(name: string) {
    actions.mounts.value = name
    actions.mountsOpen.value = true
}
const shortcut = ref<{name: string; kind: 'outbox' | 'orchestration'}>()

const props = defineProps<{
    sortField: string | null; sortDesc: boolean; sortable: ReadonlySet<string>
    columns: ColumnHead[]; repos: RepoRow[]; folded: ReadonlySet<string>
    context: ReadonlySet<string>; selectionEnabled: boolean; selecting: boolean; selected: string[]; cursor?: string | null; docked?: boolean
}>()
const emit = defineEmits<{select: [name: string, gesture: RowSelectionGesture]; cursor: [name: string]; open: [name: string]; showDetails: [name: string, section?: string]; sort: [name: string]}>()
const viewport = ref<HTMLElement>()
const heading = ref<HTMLTableSectionElement>()
const headingHeight = ref<number>()
const pinnedWidth = ref<number>()
const headers = new Map<string, HTMLElement>()
function rememberHeader(name: string, el: unknown) {
    if (el instanceof HTMLElement) headers.set(name, el)
    else headers.delete(name)
}
watch(() => props.columns, async (columns, previous) => {
    const focused = document.activeElement
    const index = previous.findIndex(col => headers.get(col.name)?.contains(focused))
    if (index < 0 || columns.some(col => col.name === previous[index].name)) return
    await nextTick()
    if (document.activeElement === document.body) {
        headers.get(columns[Math.min(index, columns.length - 1)]?.name)?.querySelector<HTMLElement>('[aria-haspopup="menu"]')?.focus()
    }
})
defineExpose({viewport})
const chooserOpen = ref(false)
const chooserAnchor = ref<HTMLElement>()
const addColumnPrefix = 'add-column:'
const modes = {number: 'Number', bar: 'Bar', both: 'Both'} satisfies Record<DisplayMode, string>
const displayModes = computed(() => dashboard?.state.viewSettings?.display_modes)
const finePointer = useMediaQuery('(hover: hover) and (pointer: fine)')
const draggedColumn = ref<string>()
const dropPoint = ref<{name: string; side: 'before' | 'after'}>()
function canDrag(name: string) {
    return finePointer.value && !!dashboard?.state.viewSettings && name !== 'name'
}
function startDrag(name: string, event: DragEvent) {
    if (!canDrag(name)) return
    draggedColumn.value = name
    if (event.dataTransfer) {
        event.dataTransfer.effectAllowed = 'move'
        // The browser captures the labelled header as its native drag image.
        event.dataTransfer.setData('text/plain', name)
    }
}
function endDrag() {
    draggedColumn.value = undefined
    dropPoint.value = undefined
}
function hoverColumn(name: string, event: DragEvent) {
    if (!draggedColumn.value || name === draggedColumn.value) {
        dropPoint.value = undefined
        return
    }
    const header = event.currentTarget as HTMLElement
    const {left, width} = header.getBoundingClientRect()
    const trailingHalf = event.clientX > left + width / 2
    const rtl = getComputedStyle(header).direction === 'rtl'
    const side = trailingHalf !== rtl ? 'after' : 'before'
    if (name === 'name' && side === 'before') {
        dropPoint.value = undefined
        return
    }
    event.preventDefault()
    if (event.dataTransfer) event.dataTransfer.dropEffect = 'move'
    dropPoint.value = {name, side}
}
function leaveColumn(name: string, event: DragEvent) {
    if (dropPoint.value?.name === name && !(event.currentTarget as HTMLElement).contains(event.relatedTarget as Node | null)) {
        dropPoint.value = undefined
    }
}
function dropColumn(name: string, event: DragEvent) {
    const source = draggedColumn.value
    const point = dropPoint.value
    endDrag()
    if (!source || point?.name !== name || !canDrag(source)) return
    event.preventDefault()
    const current = props.columns.map(column => column.name)
    if (!current.includes(source)) return
    const next = current.filter(column => column !== source)
    const index = next.indexOf(name)
    const insertAt = index + Number(point.side === 'after')
    if (index < 0 || insertAt < 1) return
    next.splice(insertAt, 0, source)
    if (next.some((column, i) => column !== current[i])) dashboard?.saveViewColumns(next)
}
function columnItems(name: string): MenuEntry[] {
    const items: MenuEntry[] = []
    if (props.sortable.has(name)) items.push(
        {value: 'asc', label: 'Sort ascending', icon: 'page-up'}, {value: 'desc', label: 'Sort descending', icon: 'page-down'},
    )
    if (dashboard?.state.viewSettings?.fields.some(field => field.name === name && field.resource_display)) items.push({
        kind: 'group', heading: 'Display', selected: dashboard.effectiveDisplayModes?.[name] ?? 'both',
        items: Object.entries(modes).map(([value, label]) => ({value, label})),
    })
    const shown = new Set(props.columns.map(column => column.name))
    const hidden = dashboard?.state.viewSettings?.fields.filter(field => field.name !== 'name' && !shown.has(field.name)) ?? []
    if (hidden.length) items.push({kind: 'submenu', label: 'Add column right', icon: 'add', items: [{
        kind: 'group', heading: 'Hidden columns', items: hidden.map(field => ({value: addColumnPrefix + field.name, label: field.label})),
    }]})
    if (name !== 'name') items.push({value: 'hide', label: 'Hide column', icon: 'visibility'})
    items.push({value: 'columns', label: 'Columns…', icon: 'settings'})
    return items
}
function columnAction(name: string, action: string) {
    if (action === 'asc' || action === 'desc') dashboard?.sortViewDirection(name, action === 'desc')
    else if (action.startsWith(addColumnPrefix)) dashboard?.insertViewColumn(name, action.slice(addColumnPrefix.length))
    else if (action === 'hide' && name !== 'name') dashboard?.hideViewColumn(name)
    else if (Object.hasOwn(modes, action)) dashboard?.saveColumnDisplay(name, action as DisplayMode)
    else if (action === 'columns') {
        chooserAnchor.value = headers.get(name)?.querySelector<HTMLElement>('[aria-haspopup="menu"]') ?? undefined
        chooserOpen.value = true
    }
}
let observer: ResizeObserver | undefined
onMounted(() => {
    if (!heading.value || typeof ResizeObserver === 'undefined') return
    observer = new ResizeObserver(entries => {
        for (const entry of entries) {
            if (entry.target === heading.value) headingHeight.value = entry.borderBoxSize?.[0]?.blockSize ?? heading.value?.offsetHeight
            else pinnedWidth.value = entry.borderBoxSize?.[0]?.inlineSize ?? (entry.target as HTMLElement).offsetWidth
        }
    })
    observer.observe(heading.value)
    const identity = headers.get('name')
    if (identity) observer.observe(identity)
})
onBeforeUnmount(() => observer?.disconnect())
</script>

<template>
    <div ref="viewport" class="table-scroll" :style="{'--table-heading-height': headingHeight === undefined ? undefined : `${headingHeight}px`, '--pinned-width': pinnedWidth === undefined ? undefined : `${pinnedWidth}px`}">
        <table aria-label="Containers">
            <thead ref="heading">
                <tr>
                    <th v-for="column in columns" :key="column.name" :ref="el => rememberHeader(column.name, el)" scope="col" :aria-label="column.header" :class="{'identity-cell': column.name === 'name', 'dragging-column': draggedColumn === column.name}" :aria-sort="sortField === column.name ? (sortDesc ? 'descending' : 'ascending') : undefined"
                        :draggable="canDrag(column.name)" :data-drop="dropPoint?.name === column.name ? dropPoint.side : undefined"
                        @dragstart="startDrag(column.name, $event)" @dragend="endDrag" @dragover="hoverColumn(column.name, $event)" @dragleave="leaveColumn(column.name, $event)" @drop="dropColumn(column.name, $event)">
                        <div class="column-heading">
                            <button v-if="sortable.has(column.name)" class="ui-focus-ring" type="button" @click="emit('sort', column.name)">{{ column.header }}<span v-if="sortField === column.name" aria-hidden="true" class="sort-mark">{{ sortDesc ? '▼' : '▲' }}</span></button>
                            <template v-else>{{ column.header }}</template>
                            <span v-if="dashboard?.state.viewSettings" class="column-menu"><Menu :label="`${column.header} column menu`" :items="columnItems(column.name)" @select="columnAction(column.name, $event)"><template #trigger><IconButton icon="menu" :label="`${column.header} column menu`" inline-header /></template></Menu></span>
                        </div>
                    </th>
                    <td class="table-spacer" aria-hidden="true" />
                    <th scope="col" aria-label="Actions" class="actions-heading" />
                </tr>
            </thead>
            <tbody v-for="repo in repos" :key="repo.prefix" :data-repo="repo.prefix">
                <tr class="repo-row"><th scope="rowgroup" :colspan="columns.length + 2"><div class="repo-heading-sticky"><slot name="heading" :repo="repo" /></div></th></tr>
                <ContainerListRow v-for="row in folded.has(repo.prefix) ? [] : repo.containers" :key="row.name"
                    :row="row" :prefix="repo.prefix" :columns="columns" :display-modes="displayModes" :dragged-column="draggedColumn" :context="context.has(row.name)" :selection-enabled="selectionEnabled"
                    :selecting="selecting" :selected="selected.includes(row.name)" :cursor="cursor === row.name" @select="emit('select', row.name, $event)"
                    :docked="docked" @show-details="emit('showDetails', row.name, $event)" @cursor="emit('cursor', row.name)" @open="emit('open', row.name)" @shortcut="shortcut = {name: row.name, kind: $event}" @mounts="openMounts(row.name)" @network="actions.select($event, row.name)" />
            </tbody>
        </table>
    </div>
    <ColumnChooser v-if="dashboard?.state.viewSettings" v-model:open="chooserOpen" :anchor="chooserAnchor" :settings="dashboard.state.viewSettings"
        :pending="dashboard.state.viewSettingsPending" :error="dashboard.state.viewSettingsError" @change="dashboard.saveViewColumns($event)" />
    <ContextActionViews v-if="dashboard" :actions="actions" />
    <OutboxDialog v-if="shortcut?.kind === 'outbox'" :name="shortcut.name" open @update:open="!$event && (shortcut = undefined)" />
    <OrchestrationDialog v-if="shortcut?.kind === 'orchestration'" :name="shortcut.name" open @update:open="!$event && (shortcut = undefined)" />
</template>

<style scoped>
.table-scroll { isolation: isolate; overflow: auto; overscroll-behavior: contain; scroll-padding-top: var(--table-heading-height, var(--md-space-32)); scroll-padding-inline-start: var(--pinned-width, 0); flex: 1 1 auto; min-height: 0; }
table { min-width: var(--list-table-min, var(--md-layout-list-table-min)); width: 100%; border-collapse: separate; border-spacing: 0; }
thead th:first-child, .repo-row th { padding-inline-start: var(--list-gutter, var(--md-space-16)); }
.actions-heading { text-align: center; width: var(--md-target-min); padding-inline-start: 0; padding-inline-end: var(--list-gutter, var(--md-space-16)); }
.identity-cell { position: sticky; inset-inline-start: 0; z-index: var(--md-layer-sticky); background: var(--md-surface); }
.table-spacer { width: 100%; border-bottom: 1px solid var(--md-hairline); }
thead .table-spacer { position: sticky; top: 0; z-index: var(--md-layer-sticky); background: var(--md-surface); }
th { padding-inline: var(--md-space-8); border-bottom: 1px solid var(--md-hairline); text-align: start; white-space: nowrap; }
thead th { position: sticky; top: 0; z-index: var(--md-layer-sticky); background: var(--md-surface); height: var(--md-space-32); color: var(--md-on-surface-variant); font-size: var(--md-type-label-medium-size); }
thead .identity-cell { z-index: var(--md-layer-panel); }
th[draggable='true'] { cursor: grab; }
.dragging-column { opacity: var(--md-column-drag-opacity); }
th[data-drop]::after { content: ''; position: absolute; inset-block: 0; width: var(--md-column-drop-width); background: var(--md-primary); pointer-events: none; }
th[data-drop='before']::after { inset-inline-start: 0; }
th[data-drop='after']::after { inset-inline-end: 0; }
.sort-mark { margin-inline-start: var(--md-space-4); }
@media (hover: hover) and (pointer: fine) {
    .column-menu { opacity: 0; }
    th:hover .column-menu, th:focus-within .column-menu { opacity: 1; }
}
.column-heading { display: flex; align-items: center; gap: var(--md-space-4); }
.column-heading > button { border: 0; padding: 0; background: transparent; color: inherit; font: inherit; cursor: pointer; }
.repo-row th { background: var(--md-surface-container-low); border-color: var(--md-outline); }
.repo-heading-sticky { position: sticky; inset-inline-start: var(--list-gutter, var(--md-space-16)); width: fit-content; max-width: 100%; }
</style>
