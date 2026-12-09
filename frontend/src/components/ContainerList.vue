<script setup lang="ts">
import {computed, onBeforeUnmount, onMounted, ref} from 'vue'
import type {ColumnHead, DisplayMode, RepoRow} from '../protocol'
import ContainerListRow from './ContainerListRow.vue'
import ColumnChooser from './ColumnChooser.vue'
import {useDashboard} from '../dashboard'
import OutboxDialog from './OutboxDialog.vue'
import OrchestrationDialog from './OrchestrationDialog.vue'
import type {RowSelectionGesture} from '../composables/useContainerRowGestures'
import Menu from './ui/Menu.vue'
import IconButton from './ui/IconButton.vue'
import type {MenuEntry} from './ui/menuTree'

const dashboard = useDashboard()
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
defineExpose({viewport})
const chooserOpen = ref(false)
const chooserAnchor = ref<HTMLElement>()
const modes = {number: 'Number', bar: 'Bar', both: 'Both'} satisfies Record<DisplayMode, string>
const displayModes = computed(() => dashboard?.state.viewSettings?.display_modes)
function columnItems(name: string): MenuEntry[] {
    const items: MenuEntry[] = []
    if (props.sortable.has(name)) items.push(
        {value: 'asc', label: 'Sort ascending', icon: 'page-up'}, {value: 'desc', label: 'Sort descending', icon: 'page-down'},
    )
    if (['cpu', 'context', 'mem', 'mem_used', 'mem_pct'].includes(name)) items.push({
        kind: 'group', heading: 'Display', selected: displayModes.value?.[name] ?? 'both',
        items: Object.entries(modes).map(([value, label]) => ({value, label})),
    })
    if (name !== 'name') items.push({value: 'hide', label: 'Hide column', icon: 'visibility'})
    items.push({value: 'columns', label: 'Columns…', icon: 'settings'})
    return items
}
function columnAction(name: string, action: string) {
    if (action === 'asc' || action === 'desc') dashboard?.sortViewDirection(name, action === 'desc')
    else if (action === 'hide' && name !== 'name') dashboard?.hideViewColumn(name)
    else if (Object.hasOwn(modes, action)) dashboard?.saveColumnDisplay(name, action as DisplayMode)
    else if (action === 'columns') {
        chooserAnchor.value?.scrollIntoView?.({block: 'nearest', inline: 'nearest'})
        chooserOpen.value = true
    }
}
const shown = computed(() => props.columns)
const indices = computed(() => shown.value.map(column => props.columns.indexOf(column)))
let observer: ResizeObserver | undefined
onMounted(() => {
    if (!viewport.value || typeof ResizeObserver === 'undefined') return
    observer = new ResizeObserver(entries => {
        for (const entry of entries) {
            if (entry.target === heading.value) headingHeight.value = entry.borderBoxSize?.[0]?.blockSize ?? heading.value?.offsetHeight
        }
    })
    observer.observe(viewport.value)
    if (heading.value) observer.observe(heading.value)
})
onBeforeUnmount(() => observer?.disconnect())
</script>

<template>
    <div ref="viewport" class="table-scroll" :style="{'--table-heading-height': headingHeight === undefined ? undefined : `${headingHeight}px`}">
        <table aria-label="Containers">
            <thead ref="heading">
                <tr>
                    <th v-for="column in shown" :key="column.name" scope="col" :aria-label="column.header" :class="{'identity-cell': column.name === 'name'}" :aria-sort="sortField === column.name ? (sortDesc ? 'descending' : 'ascending') : undefined">
                        <button v-if="sortable.has(column.name)" class="ui-focus-ring" type="button" @click="emit('sort', column.name)">{{ column.header }}<span v-if="sortField === column.name" aria-hidden="true" class="sort-mark">{{ sortDesc ? '▼' : '▲' }}</span></button>
                        <template v-else>{{ column.header }}</template>
                        <span v-if="dashboard?.state.viewSettings" class="column-menu"><Menu :label="`${column.header} column menu`" :items="columnItems(column.name)" @select="columnAction(column.name, $event)"><template #trigger><IconButton icon="menu" :label="`${column.header} column menu`" compact /></template></Menu></span>
                    </th>
                    <th scope="col"><span class="visually-hidden">Actions</span><span ref="chooserAnchor"><ColumnChooser v-if="dashboard?.state.viewSettings" v-model:open="chooserOpen" :settings="dashboard.state.viewSettings" :pending="dashboard.state.viewSettingsPending" :error="dashboard.state.viewSettingsError" @change="dashboard.saveViewColumns($event)" /></span></th>
                </tr>
            </thead>
            <tbody v-for="repo in repos" :key="repo.prefix" :data-repo="repo.prefix">
                <tr class="repo-row"><th scope="rowgroup" :colspan="shown.length + 1"><div class="repo-heading-sticky"><slot name="heading" :repo="repo" /></div></th></tr>
                <ContainerListRow v-for="row in folded.has(repo.prefix) ? [] : repo.containers" :key="row.name"
                    :row="row" :prefix="repo.prefix" :columns="shown" :cell-indices="indices" :display-modes="displayModes" :context="context.has(row.name)" :selection-enabled="selectionEnabled"
                    :selecting="selecting" :selected="selected.includes(row.name)" :cursor="cursor === row.name" @select="emit('select', row.name, $event)"
                    :docked="docked" @show-details="emit('showDetails', row.name, $event)" @cursor="emit('cursor', row.name)" @open="emit('open', row.name)" @shortcut="shortcut = {name: row.name, kind: $event}" />
            </tbody>
        </table>
    </div>
    <OutboxDialog v-if="shortcut?.kind === 'outbox'" :name="shortcut.name" open @update:open="!$event && (shortcut = undefined)" />
    <OrchestrationDialog v-if="shortcut?.kind === 'orchestration'" :name="shortcut.name" open @update:open="!$event && (shortcut = undefined)" />
</template>

<style scoped>
.table-scroll { isolation: isolate; overflow: auto; overscroll-behavior: contain; scroll-padding-top: var(--table-heading-height, var(--md-space-32)); flex: 1 1 auto; min-height: 0; }
table { min-width: var(--list-table-min, var(--md-layout-list-table-min)); width: 100%; border-collapse: separate; border-spacing: 0; }
thead th:first-child, .repo-row th { padding-inline-start: var(--list-gutter, var(--md-space-16)); }
thead th:last-child { padding-inline-end: var(--list-gutter, var(--md-space-16)); }
.identity-cell { position: sticky; inset-inline-start: 0; z-index: var(--md-layer-sticky); background: var(--md-surface); }
th { padding-inline: var(--md-space-8); border-bottom: 1px solid var(--md-hairline); text-align: start; white-space: nowrap; }
thead th { position: sticky; top: 0; z-index: var(--md-layer-sticky); background: var(--md-surface); height: var(--md-space-32); color: var(--md-on-surface-variant); font-size: var(--md-type-label-medium-size); }
thead .identity-cell { z-index: var(--md-layer-panel); }
.sort-mark { margin-inline-start: var(--md-space-4); }
@media (hover: hover) and (pointer: fine) {
    .column-menu { opacity: 0; }
    th:hover .column-menu, th:focus-within .column-menu { opacity: 1; }
}
thead button { border: 0; padding: 0; background: transparent; color: inherit; font: inherit; cursor: pointer; }
.repo-row th { background: var(--md-surface-container-low); border-color: var(--md-outline); }
.repo-heading-sticky { position: sticky; inset-inline-start: var(--list-gutter, var(--md-space-16)); width: fit-content; max-width: 100%; }
</style>
