<script setup lang="ts">
import type {ColumnHead, RepoRow} from '../protocol'
import ContainerListRow from './ContainerListRow.vue'
import type {RowSelectionGesture} from '../composables/useContainerRowGestures'

defineProps<{
    sortField: string | null; sortDesc: boolean; sortable: ReadonlySet<string>
    columns: ColumnHead[]; repos: RepoRow[]; folded: ReadonlySet<string>
    context: ReadonlySet<string>; selectionEnabled: boolean; selecting: boolean; selected: string[]; cursor?: string | null
}>()
const emit = defineEmits<{select: [name: string, gesture: RowSelectionGesture]; cursor: [name: string]; open: [name: string]; sort: [name: string]}>()
</script>

<template>
    <div class="table-scroll">
        <table aria-label="Containers">
            <thead>
                <tr>
                    <th v-for="column in columns" :key="column.name" scope="col" :aria-sort="sortField === column.name ? (sortDesc ? 'descending' : 'ascending') : undefined">
                        <button v-if="sortable.has(column.name)" type="button" @click="emit('sort', column.name)">{{ column.header }}<span v-if="sortField === column.name"> {{ sortDesc ? '▼' : '▲' }}</span></button>
                        <template v-else>{{ column.header }}</template>
                    </th>
                    <th scope="col"><span class="visually-hidden">Actions</span></th>
                </tr>
            </thead>
            <tbody v-for="repo in repos" :key="repo.prefix" :data-repo="repo.prefix">
                <tr class="repo-row"><th scope="rowgroup" :colspan="columns.length + 1"><slot name="heading" :repo="repo" /></th></tr>
                <ContainerListRow v-for="row in folded.has(repo.prefix) ? [] : repo.containers" :key="row.name"
                    :row="row" :columns="columns" :context="context.has(row.name)" :selection-enabled="selectionEnabled"
                    :selecting="selecting" :selected="selected.includes(row.name)" :cursor="cursor === row.name" @select="emit('select', row.name, $event)"
                    @cursor="emit('cursor', row.name)" @open="emit('open', row.name)" />
            </tbody>
        </table>
    </div>
</template>

<style scoped>
.table-scroll { overflow-x: auto; }
table { width: 100%; border-collapse: collapse; }
th { padding-inline: var(--md-space-8); border-bottom: 1px solid var(--md-hairline); text-align: start; white-space: nowrap; }
thead th { height: var(--md-space-32); color: var(--md-on-surface-variant); font-size: var(--md-type-label-medium-size); }
thead button { border: 0; padding: 0; background: transparent; color: inherit; font: inherit; cursor: pointer; }
.repo-row th { background: var(--md-surface-container-low); border-color: var(--md-outline); }
</style>
