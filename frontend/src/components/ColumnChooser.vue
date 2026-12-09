<script setup lang="ts">
import {computed, ref, watch} from 'vue'
import type {ViewSettings} from '../protocol'
import Dialog from './ui/Dialog.vue'
import IconButton from './ui/IconButton.vue'

const props = defineProps<{settings: ViewSettings; pending?: boolean; error?: string | null}>()
const emit = defineEmits<{change: [columns: string[]]}>()
const open = defineModel<boolean>('open', {default: false})
const order = ref<string[]>([])
const enabled = ref<string[]>([])
const dragged = ref<string | null>(null)
watch(() => props.settings, settings => {
    enabled.value = [...settings.columns]
    const known = settings.fields.map(field => field.name)
    order.value = [...settings.columns, ...order.value, ...known].filter((name, index, all) => known.includes(name) && all.indexOf(name) === index)
}, {immediate: true})
// A refused or lost write leaves the last server-confirmed selection in effect.
watch(() => props.error, error => {
    if (error) enabled.value = [...props.settings.columns]
})
const fields = computed(() => order.value.flatMap(name => {
    const field = props.settings.fields.find(item => item.name === name)
    return field ? [field] : []
}))
function toggle(name: string, checked: boolean) {
    const selected = new Set(enabled.value)
    if (checked) selected.add(name); else selected.delete(name)
    enabled.value = order.value.filter(item => selected.has(item))
    emit('change', enabled.value)
}
function move(name: string, direction: number) {
    const index = order.value.indexOf(name)
    const target = index + direction
    if (index < 1 || target < 1 || target >= order.value.length) return
    const next = [...order.value]
    ;[next[index], next[target]] = [next[target], next[index]]
    order.value = next
    const selected = new Set(enabled.value)
    enabled.value = next.filter(item => selected.has(item))
    emit('change', enabled.value)
}
function drop(target: string) {
    const source = dragged.value
    dragged.value = null
    if (!source || source === 'name' || target === 'name' || source === target) return
    const sourceIndex = order.value.indexOf(source)
    const targetIndex = order.value.indexOf(target)
    if (sourceIndex < 1 || targetIndex < 1) return
    const next = order.value.filter(name => name !== source)
    next.splice(targetIndex, 0, source)
    order.value = next
    const selected = new Set(enabled.value)
    enabled.value = next.filter(name => selected.has(name))
    emit('change', enabled.value)
}
</script>

<template>
    <Dialog v-model:open="open" title="Columns" placement="popover" preserve-scroll>
        <template #trigger><IconButton icon="settings" label="Choose columns" compact :busy="pending" /></template>
        <p class="hint">Drag to reorder</p>
        <p v-if="pending" role="status" class="hint">Saving columns...</p>
        <p v-if="error" role="alert" class="error">{{ error }}</p>
        <div v-for="(field, index) in fields" :key="field.name" class="column-row" :draggable="field.name !== 'name'"
            @dragstart="dragged = field.name" @dragend="dragged = null" @dragover.prevent @drop.prevent="drop(field.name)">
            <label><input type="checkbox" :checked="enabled.includes(field.name)" :disabled="field.name === 'name'"
                @change="toggle(field.name, ($event.target as HTMLInputElement).checked)" /> {{ field.label }}</label>
            <span v-if="field.name === 'name'" class="hint">Always</span>
            <span v-else>
                <IconButton icon="page-up" :label="`Move ${field.label} up`" :disabled="index <= 1" @click="move(field.name, -1)" />
                <IconButton icon="page-down" :label="`Move ${field.label} down`" :disabled="index === fields.length - 1" @click="move(field.name, 1)" />
            </span>
        </div>
    </Dialog>
</template>

<style scoped>
.error { color: var(--md-error); }
.hint { color: var(--md-on-surface-variant); font-size: var(--md-type-label-medium-size); }
.column-row { display: flex; align-items: center; justify-content: space-between; gap: var(--md-space-16); min-height: var(--md-target-min); padding-inline: var(--md-space-8); }
.column-row label { flex: 1; cursor: pointer; }
</style>
