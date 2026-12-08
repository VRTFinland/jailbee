<script setup lang="ts">
import {computed, onBeforeUnmount, onMounted, ref} from 'vue'
import type {ColumnHead, RepoRow} from '../protocol'
import {fitListColumns} from './listColumns'
import ContainerListRow from './ContainerListRow.vue'
import ColumnChooser from './ColumnChooser.vue'
import {useDashboard} from '../dashboard'
import OutboxDialog from './OutboxDialog.vue'
import OrchestrationDialog from './OrchestrationDialog.vue'
const dashboard = useDashboard()
const shortcut = ref<{name: string; kind: 'outbox' | 'orchestration'}>()
const outboxOpen = ref(false)
function openShortcut(name: string, kind: 'outbox' | 'orchestration') {
    shortcut.value = {name, kind}
    outboxOpen.value = kind === 'outbox'
}
import type {RowSelectionGesture} from '../composables/useContainerRowGestures'

const props = defineProps<{
    sortField: string | null; sortDesc: boolean; sortable: ReadonlySet<string>
    columns: ColumnHead[]; repos: RepoRow[]; folded: ReadonlySet<string>
    context: ReadonlySet<string>; selectionEnabled: boolean; selecting: boolean; selected: string[]; cursor?: string | null; docked?: boolean
}>()
const emit = defineEmits<{select: [name: string, gesture: RowSelectionGesture]; cursor: [name: string]; open: [name: string]; showDetails: [name: string, section?: string]; sort: [name: string]}>()
const viewport = ref<HTMLElement>()
defineExpose({viewport})
const width = ref(Infinity)
const shown = computed(() => fitListColumns(props.columns, width.value))
const indices = computed(() => shown.value.map(column => props.columns.indexOf(column)))
let observer: ResizeObserver | undefined
onMounted(() => {
    if (!viewport.value || typeof ResizeObserver === 'undefined') return
    observer = new ResizeObserver(([entry]) => { if (entry.contentRect.width > 0) width.value = entry.contentRect.width })
    observer.observe(viewport.value)
})
onBeforeUnmount(() => observer?.disconnect())
</script>

<template>
    <div ref="viewport" class="table-scroll">
        <table aria-label="Containers">
            <thead>
                <tr>
                    <th v-for="column in shown" :key="column.name" scope="col" :class="{'identity-cell': column.name === 'name'}" :aria-sort="sortField === column.name ? (sortDesc ? 'descending' : 'ascending') : undefined">
                        <button v-if="sortable.has(column.name)" class="ui-focus-ring" type="button" @click="emit('sort', column.name)">{{ column.header }}<span v-if="sortField === column.name" aria-hidden="true" class="sort-mark">{{ sortDesc ? '▼' : '▲' }}</span></button>
                        <template v-else>{{ column.header }}</template>
                    </th>
                    <th scope="col"><span class="visually-hidden">Actions</span><ColumnChooser v-if="dashboard?.state.viewSettings" :settings="dashboard.state.viewSettings" :pending="dashboard.state.viewSettingsPending" :error="dashboard.state.viewSettingsError" @change="dashboard.saveViewColumns($event)" /></th>
                </tr>
            </thead>
            <tbody v-for="repo in repos" :key="repo.prefix" :data-repo="repo.prefix">
                <tr class="repo-row"><th scope="rowgroup" :colspan="shown.length + 1"><div class="repo-heading-sticky"><slot name="heading" :repo="repo" /></div></th></tr>
                <ContainerListRow v-for="row in folded.has(repo.prefix) ? [] : repo.containers" :key="row.name"
                    :row="row" :prefix="repo.prefix" :columns="shown" :cell-indices="indices" :context="context.has(row.name)" :selection-enabled="selectionEnabled"
                    :selecting="selecting" :selected="selected.includes(row.name)" :cursor="cursor === row.name" @select="emit('select', row.name, $event)"
                    :docked="docked" @show-details="emit('showDetails', row.name, $event)" @cursor="emit('cursor', row.name)" @open="emit('open', row.name)" @shortcut="openShortcut(row.name, $event)" />
            </tbody>
        </table>
    </div>
    <OutboxDialog v-if="shortcut?.kind === 'outbox'" :name="shortcut.name" :open="outboxOpen" @update:open="outboxOpen = $event; if (!$event) shortcut = undefined" />
    <OrchestrationDialog v-if="shortcut?.kind === 'orchestration'" :name="shortcut.name" open @update:open="!$event && (shortcut = undefined)" />
</template>

<style scoped>
.table-scroll { isolation: isolate; overflow: auto; scroll-padding-top: var(--md-space-32); flex: 1 1 auto; min-height: 0; }
table { min-width: calc(var(--md-target-min) * 7); width: 100%; border-collapse: separate; border-spacing: 0; }
.identity-cell { position: sticky; inset-inline-start: 0; z-index: var(--md-layer-sticky); background: var(--md-surface); }
th { padding-inline: var(--md-space-8); border-bottom: 1px solid var(--md-hairline); text-align: start; white-space: nowrap; }
thead th { position: sticky; top: 0; z-index: var(--md-layer-sticky); background: var(--md-surface); height: var(--md-space-32); color: var(--md-on-surface-variant); font-size: var(--md-type-label-medium-size); }
thead .identity-cell { z-index: var(--md-layer-panel); }
.sort-mark { margin-inline-start: var(--md-space-4); }
thead button { border: 0; padding: 0; background: transparent; color: inherit; font: inherit; cursor: pointer; }
.repo-row th { background: var(--md-surface-container-low); border-color: var(--md-outline); }
.repo-heading-sticky { position: sticky; inset-inline-start: var(--md-space-8); width: fit-content; max-width: 100%; }
</style>
