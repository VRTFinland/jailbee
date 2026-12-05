<script setup lang="ts">
import {computed, nextTick, ref, watch} from "vue"
import {DropdownMenuRoot, DropdownMenuTrigger, DropdownMenuPortal, DropdownMenuContent, DropdownMenuItem} from "reka-ui"
import {useOverlayScope} from "./overlayScope"
import MenuEntries from "./MenuEntries.vue"
import Icon from "./Icon.vue"
import "./state-layer.css"
import "./overlays.css"
import type {MenuEntry, MenuSubmenu} from "./menuTree"

export type {MenuItem, MenuEntry} from "./menuTree"
const props = defineProps<{label: string; items: MenuEntry[]}>()
defineEmits<{select: [value: string]}>()
const open = defineModel<boolean>("open", {default: false})
const anchor = ref<HTMLElement>()
const content = ref<InstanceType<typeof DropdownMenuContent>>()
const scope = useOverlayScope(anchor, open)
const path = ref<MenuSubmenu[]>([])
const entries = computed(() => path.value.at(-1)?.items ?? props.items)
watch(open, value => { if (!value) path.value = [] })
function panel(): HTMLElement | undefined { return content.value?.$el }
async function enter(entry: MenuSubmenu) {
    path.value.push(entry)
    await nextTick()
    panel()?.querySelector<HTMLElement>(entry.childContainers ? '[data-container] .list-row-link' : '[role="menuitem"]:not([data-back])')?.focus()
}
async function back() {
    const origin = path.value.pop()
    await nextTick()
    Array.from(panel()?.querySelectorAll<HTMLElement>('[data-submenu]') ?? [])
        .find(row => row.dataset.submenu === origin?.label)?.focus()
}
function onKey(event: KeyboardEvent) {
    if (event.ctrlKey || event.metaKey || event.altKey || (event.target as HTMLElement)?.closest('input, textarea, [contenteditable="true"]')) return
    if (event.key === 'Escape' && path.value.length) {
        event.preventDefault(); event.stopPropagation(); void back(); return
    }
    if (['ArrowDown', 'ArrowUp', 'Home', 'End'].includes(event.key)) {
        const selector = path.value.at(-1)?.childContainers
            ? '[data-back], [data-container] a[href], [data-container] button:not(:disabled)'
            : '[role="menuitem"]'
        const rows = Array.from(panel()?.querySelectorAll<HTMLElement>(selector) ?? [])
        if (rows.length) {
            const index = rows.indexOf(document.activeElement as HTMLElement)
            const next = event.key === 'Home' ? 0 : event.key === 'End' ? rows.length - 1 : (index + (event.key === 'ArrowDown' ? 1 : -1) + rows.length) % rows.length
            event.preventDefault(); event.stopPropagation(); rows[next]?.focus()
        }
        return
    }
    const row = Array.from(panel()?.querySelectorAll<HTMLElement>('[data-hotkey]:not([data-disabled])') ?? [])
        .find(row => row.dataset.hotkey === event.key)
    if (row) { event.preventDefault(); event.stopPropagation(); row.click() }
}
</script>

<template>
    <span ref="anchor">
        <DropdownMenuRoot v-model:open="open">
            <DropdownMenuTrigger as-child><slot name="trigger" /></DropdownMenuTrigger>
            <DropdownMenuPortal>
                <div v-if="open" v-bind="scope" class="ui-overlay-scope">
                    <DropdownMenuContent ref="content" :aria-label="label" :aria-labelledby="undefined" class="ui-popup" :side-offset="4" align="end" loop @keydown.capture="onKey" @escape-key-down="event => { if (path.length) event.preventDefault() }">
                        <DropdownMenuItem v-if="path.length" data-back class="ui-option ui-state-layer ui-focus-ring" @select.prevent="back"><Icon name="back" size="small" /><span>Back</span></DropdownMenuItem>
                        <slot v-if="path.at(-1)?.childContainers" name="children" :names="path.at(-1)?.childContainers" :close="() => open = false" />
                        <MenuEntries v-else :entries="entries" :scope="scope" @select="$emit('select', $event)" @enter="enter" />
                    </DropdownMenuContent>
                </div>
            </DropdownMenuPortal>
        </DropdownMenuRoot>
    </span>
</template>
