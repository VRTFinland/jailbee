<script setup lang="ts">
// A server-resolved action menu behind the more button. The server owns the
// grouping (item sections plus section descriptors); `select` emits only the
// opaque item id.
import {computed} from "vue"
import MenuButton from "./MenuButton.vue"
import Menu from "./Menu.vue"
import {actionMenuEntries, type MenuEntry, type MenuItem} from "./menuTree"
import type {ActionMenuEntry, ActionMenuItem, MenuSection} from "../../protocol"

export type {ActionMenuItem}
const props = defineProps<{label: string; items: ActionMenuEntry[]; sections?: MenuSection[]; running?: boolean; pointer?: {x: number; y: number}; viewportAnchor?: boolean; localAction?: {item: MenuItem; run: () => void}}>()
const emit = defineEmits<{select: [id: string, containerName?: string]}>()
const open = defineModel<boolean>("open", {default: false})
const entries = computed<MenuEntry[]>(() => {
    const actions = actionMenuEntries(props.items, props.sections)
    return props.localAction ? [...actions, {kind: 'group', items: [props.localAction.item]}] : actions
})
function select(id: string, containerName?: string) {
    if (!containerName && props.localAction?.item.value === id) props.localAction.run()
    else emit('select', id, containerName)
}
</script>

<template>
    <span @click.stop @pointerdown.stop>
        <Menu v-model:open="open" :label="label" :items="entries" :pointer="pointer" :viewport-anchor="viewportAnchor" @select="select">
            <template #trigger><slot name="trigger" :running="running"><MenuButton data-row-menu icon="menu" :label="running ? `${label}, working` : label" :running="running" title="Context menu (Ctrl+K / Cmd+K)" /></slot></template>
            <template #leading="slotProps"><slot name="leading" v-bind="slotProps" /></template>
            <template #children="slotProps"><slot name="children" v-bind="slotProps" /></template>
            <template #container="slotProps"><slot name="container" v-bind="slotProps" /></template>
        </Menu>
    </span>
</template>
