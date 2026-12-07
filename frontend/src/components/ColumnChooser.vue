<script setup lang="ts">
import {computed, ref, watch} from 'vue'
import type {ViewSettings} from '../protocol'
import Dialog from './ui/Dialog.vue'
import IconButton from './ui/IconButton.vue'

const props = defineProps<{settings: ViewSettings}>()
const emit = defineEmits<{change: [columns: string[]]}>()
const order = ref<string[]>([])
const dragged = ref<string | null>(null)
watch(() => props.settings, settings => {
    const known = settings.fields.map(field => field.name)
    order.value = [...settings.columns, ...order.value, ...known].filter((name, index, all) => known.includes(name) && all.indexOf(name) === index)
}, {immediate: true})
const fields = computed(() => order.value.flatMap(name => {
    const field = props.settings.fields.find(item => item.name === name)
    return field ? [field] : []
}))
function toggle(name: string, checked: boolean) {
    const enabled = new Set(props.settings.columns)
    if (checked) enabled.add(name); else enabled.delete(name)
    emit('change', order.value.filter(item => enabled.has(item)))
}
function move(name: string, direction: number) {
    const index = order.value.indexOf(name)
    const target = index + direction
    if (index < 1 || target < 1 || target >= order.value.length) return
    const next = [...order.value]
    ;[next[index], next[target]] = [next[target], next[index]]
    order.value = next
    const enabled = new Set(props.settings.columns)
    emit('change', next.filter(item => enabled.has(item)))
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
    const enabled = new Set(props.settings.columns)
    emit('change', next.filter(name => enabled.has(name)))
}
</script>

<template>
    <Dialog title="Columns" placement="popover" preserve-scroll>
        <template #trigger><IconButton icon="all" label="Choose columns" /></template>
        <p class="hint">Drag to reorder</p>
        <div v-for="(field, index) in fields" :key="field.name" class="column-row" :draggable="field.name !== 'name'"
            @dragstart="dragged = field.name" @dragend="dragged = null" @dragover.prevent @drop.prevent="drop(field.name)">
            <label><input type="checkbox" :checked="settings.columns.includes(field.name)" :disabled="field.name === 'name'"
                @change="toggle(field.name, ($event.target as HTMLInputElement).checked)" /> {{ field.label }}</label>
            <span v-if="field.name === 'name'" class="hint">Always</span>
            <span v-else>
                <button type="button" :aria-label="`Move ${field.label} up`" :disabled="index <= 1" @click="move(field.name, -1)">↑</button>
                <button type="button" :aria-label="`Move ${field.label} down`" :disabled="index === fields.length - 1" @click="move(field.name, 1)">↓</button>
            </span>
        </div>
    </Dialog>
</template>

<style scoped>
.hint { color: var(--md-on-surface-variant); font-size: var(--md-type-label-medium-size); }
.column-row { display: flex; align-items: center; justify-content: space-between; gap: var(--md-space-16); min-height: var(--md-target-min); padding-inline: var(--md-space-8); }
.column-row label { flex: 1; cursor: pointer; }
</style>
