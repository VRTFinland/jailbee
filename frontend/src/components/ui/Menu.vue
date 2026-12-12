<script setup lang="ts">
import {computed, ref} from "vue"
import {DropdownMenuRoot, DropdownMenuTrigger, DropdownMenuPortal, DropdownMenuContent, DropdownMenuItem} from "reka-ui"
import {useOverlayScope} from "./overlayScope"
import {rootZoom} from "../../composables/rootZoom"
import MenuEntries from "./MenuEntries.vue"
import SubmenuLevels from "./SubmenuLevels.vue"
import SubmenuBack from "./SubmenuBack.vue"
import {useSubmenus} from "./useSubmenus"
import "./state-layer.css"
import "./overlays.css"
import type {MenuEntry, MenuSubmenu} from "./menuTree"

export type {MenuItem, MenuEntry} from "./menuTree"
const props = defineProps<{label: string; items: MenuEntry[]; submenuMode?: 'replace'; pointer?: {x: number; y: number}; viewportAnchor?: boolean; side?: 'top' | 'bottom'}>()
defineEmits<{select: [value: string]}>()
const open = defineModel<boolean>("open", {default: false})
const anchor = ref<HTMLElement>()
const reference = computed(() => {
    const point = props.pointer
    const trigger = props.viewportAnchor ? anchor.value?.querySelector('button') : null
    if (!point && !trigger) return undefined
    // The popup is inside the zoomed root, but DOM rectangles are in viewport pixels.
    return {getBoundingClientRect: () => {
        const rect = point ? new DOMRect(point.x, point.y, 0, 0) : trigger!.getBoundingClientRect()
        const zoom = rootZoom()
        return new DOMRect(rect.x / zoom, rect.y / zoom, rect.width / zoom, rect.height / zoom)
    }}
})
const scope = useOverlayScope(anchor, open)
const navigation = useSubmenus<MenuSubmenu>(open, {
    mode: () => props.submenuMode,
    firstRow: entry => entry.childContainers ? '[data-container] .list-row-link' : '[role="menuitem"]:not([data-back])',
})
const {path, rows, enter, back} = navigation
function onKey(event: KeyboardEvent) {
    if (event.ctrlKey || event.metaKey || event.altKey || (event.target as HTMLElement)?.closest('input, textarea, select, [contenteditable="true"]')) return
    if (navigation.onKey(event)) return
    if (['ArrowDown', 'ArrowUp', 'Home', 'End'].includes(event.key)) {
        const items = rows(event, '[role="menuitem"], [role="menuitemradio"], [data-container] a[href], [data-container] button:not(:disabled)')
        if (items.length) {
            const index = items.indexOf(document.activeElement as HTMLElement)
            const next = event.key === 'Home' ? 0 : event.key === 'End' ? items.length - 1 : (index + (event.key === 'ArrowDown' ? 1 : -1) + items.length) % items.length
            event.preventDefault(); event.stopPropagation(); items[next]?.focus()
        }
        return
    }
    const row = rows(event, '[data-hotkey]:not([data-disabled])').find(row => row.dataset.hotkey === event.key)
    if (row) { event.preventDefault(); event.stopPropagation(); row.click() }
}
</script>

<template>
    <span ref="anchor">
        <DropdownMenuRoot v-model:open="open">
            <DropdownMenuTrigger as-child><slot name="trigger" /></DropdownMenuTrigger>
            <DropdownMenuPortal>
                <div v-if="open" v-bind="scope" class="ui-overlay-scope">
                    <DropdownMenuContent :aria-label="label" :aria-labelledby="undefined" class="ui-popup ui-submenus" :reference="reference" :side-offset="pointer ? 0 : 4" :side="side" :align="side === 'top' || pointer ? 'start' : 'end'" loop @keydown.capture="onKey" @escape-key-down="event => { if (path.length) navigation.onKey(event) }">
                        <SubmenuLevels :label="label" :navigation="navigation" menu v-slot="{entry, title, replace, level}">
                            <DropdownMenuItem v-if="replace" as-child @select.prevent="back"><SubmenuBack :title="title" /></DropdownMenuItem>
                            <slot v-if="entry?.childContainers" name="children" :names="entry.childContainers" :close="() => open = false" />
                            <template v-else>
                            <slot v-if="level === 0" name="leading" :close="() => open = false" />
                            <MenuEntries :entries="entry?.items ?? items" :scope="scope" :expanded="path[level]?.label"
                                @select="$emit('select', $event)" @enter="(entry, origin) => enter(entry, entry.label, origin)" />
                            </template>
                        </SubmenuLevels>
                    </DropdownMenuContent>
                </div>
            </DropdownMenuPortal>
        </DropdownMenuRoot>
    </span>
</template>
