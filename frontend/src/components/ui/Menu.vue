<script setup lang="ts">
import {computed, nextTick, ref} from "vue"
import {DropdownMenuRoot, DropdownMenuTrigger, DropdownMenuPortal, DropdownMenuContent, DropdownMenuItem} from "reka-ui"
import {useOverlayScope} from "./overlayScope"
import {rootZoom} from "../../composables/rootZoom"
import {restoreShortcutMenuOrigin, shortcutMenuOrigin} from "../../dashboardKeyboard"
import MenuEntries from "./MenuEntries.vue"
import SubmenuLevels from "./SubmenuLevels.vue"
import SubmenuBack from "./SubmenuBack.vue"
import {useSubmenus} from "./useSubmenus"
import "./state-layer.css"
import "./overlays.css"
import {currentItems, type MenuEntry, type MenuSubmenu} from "./menuTree"

export type {MenuItem, MenuEntry} from "./menuTree"
const props = defineProps<{label: string; items: MenuEntry[]; /** The entries of a child container opened inside this menu. */ containerItems?: (name: string) => MenuEntry[]; submenuMode?: 'replace'; pointer?: {x: number; y: number}; viewportAnchor?: boolean; side?: 'top' | 'bottom'}>()
defineEmits<{select: [value: string, containerName?: string]}>()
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
const navigation = useSubmenus<MenuSubmenu>(open, {mode: () => props.submenuMode})
const {path, enter, back, onKey, onEscape} = navigation
let shortcutOrigin: HTMLElement | undefined
let shortcutDismissed = false
function setOpen(value: boolean) {
    if (value) {
        shortcutOrigin = shortcutMenuOrigin(anchor.value?.querySelector('button'))
        shortcutDismissed = false
    }
    open.value = value
}
function escape(event: KeyboardEvent) {
    onEscape(event)
    if (!event.defaultPrevented) shortcutDismissed = true
}
function closeAutoFocus(event: Event) {
    const origin = shortcutDismissed ? shortcutOrigin : undefined
    shortcutOrigin = undefined
    if (event.defaultPrevented) return
    // The menu left the page a moment ago, and Reka would give focus back later still.
    // A key pressed meanwhile may have moved it: that element keeps it.
    event.preventDefault()
    const byContextMenu = outsideContextMenu
    outsideContextMenu = false
    const focused = document.activeElement
    const idle = !focused || focused === document.body || (event.target as Element | null)?.contains(focused)
    if (byContextMenu || !idle) return
    const trigger = () => anchor.value?.querySelector<HTMLElement>('[aria-haspopup="menu"]')
    if (origin) void nextTick(() => restoreShortcutMenuOrigin(origin, trigger()))
    else trigger()?.focus()
}
/** A right click outside opens something of its own there. */
let outsideContextMenu = false
function interactOutside(event: Event) {
    const {originalEvent} = (event as CustomEvent<{originalEvent: Event}>).detail
    outsideContextMenu = originalEvent instanceof MouseEvent && (originalEvent.button === 2 || (originalEvent.button === 0 && originalEvent.ctrlKey))
}
function highlightOnly(event: PointerEvent) {
    // Reka's item hover handlers move keyboard focus. Leave the visual
    // highlight to the row's CSS, without intercepting card part events.
    if (event.pointerType === 'mouse' && (event.target as Element).closest('[role="menuitem"], [role="menuitemradio"]')) {
        event.stopPropagation()
    }
}
</script>

<template>
    <span ref="anchor">
        <DropdownMenuRoot :open="open" @update:open="setOpen">
            <DropdownMenuTrigger as-child><slot name="trigger" /></DropdownMenuTrigger>
            <DropdownMenuPortal>
                <div v-if="open" v-bind="scope" class="ui-overlay-scope">
                    <DropdownMenuContent :aria-label="label" :aria-labelledby="undefined" class="ui-popup ui-submenus" :reference="reference" :side-offset="pointer ? 0 : 4" :side="side" :align="side === 'top' || pointer ? 'start' : 'end'" loop @keydown.capture="onKey" @pointermove.capture="highlightOnly" @pointerleave.capture="highlightOnly" @escape-key-down="escape" @close-auto-focus="closeAutoFocus" @interact-outside="interactOutside">
                        <SubmenuLevels :label="label" :navigation="navigation" menu v-slot="{entry, title, replace, level}">
                            <DropdownMenuItem v-if="replace" as-child @select.prevent="back"><SubmenuBack :title="title" /></DropdownMenuItem>
                            <slot v-if="entry?.childContainers" name="children" :names="entry.childContainers" :close="() => open = false" :enter="(child: MenuSubmenu, origin: HTMLElement) => enter(child, child.label, origin)" />
                            <slot v-else-if="entry?.containerName" name="container" :child-name="entry.containerName" :scope="scope" :close="() => open = false" :enter="(child: MenuSubmenu, origin: HTMLElement) => enter(child, child.label, origin)" />
                            <template v-else>
                            <slot v-if="level === 0" name="leading" :close="() => open = false" />
                            <MenuEntries :entries="currentItems(path.slice(0, level).map(opened => opened.value), items, containerItems)" :scope="scope" :expanded="path[level]?.label"
                                @select="$emit('select', $event, path.slice(0, level).reverse().find(item => item.value.containerName)?.value.containerName)" @enter="(entry, origin) => enter(entry, entry.label, origin)" />
                            </template>
                        </SubmenuLevels>
                    </DropdownMenuContent>
                </div>
            </DropdownMenuPortal>
        </DropdownMenuRoot>
    </span>
</template>
