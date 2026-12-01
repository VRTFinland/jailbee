<script setup lang="ts">
// One level of a `Menu`: rows, headed groups with dividers between them, and
// submenus that recurse into this component.
import {DropdownMenuItem, DropdownMenuGroup, DropdownMenuLabel, DropdownMenuSeparator, DropdownMenuSub,
    DropdownMenuSubTrigger, DropdownMenuSubContent, DropdownMenuPortal} from "reka-ui"
import Icon from "./Icon.vue"
import type {MenuEntry} from "./menuTree"

defineProps<{entries: MenuEntry[]; scope: Record<string, string>}>()
const emit = defineEmits<{select: [value: string]}>()
function preserveSubmenuFocus(event: PointerEvent) {
    // Reka's deferred item-leave focus reset can close an already entered portal.
    // Let the next item or outside interaction move focus instead.
    if ((event.currentTarget as HTMLElement).getAttribute("aria-expanded") === "true") event.stopImmediatePropagation()
}
function key(entry: MenuEntry, index: number) {
    return entry.kind === "group" ? `group:${index}` : entry.kind === "submenu" ? `submenu:${entry.label}` : `item:${entry.value}`
}
</script>

<template>
    <template v-for="(entry, index) in entries" :key="key(entry, index)">
        <DropdownMenuSeparator v-if="index > 0 && (entry.kind === 'group' || entries[index - 1]!.kind === 'group')" class="ui-menu-divider" />
        <DropdownMenuGroup v-if="entry.kind === 'group'">
            <DropdownMenuLabel v-if="entry.heading" class="ui-menu-heading">{{ entry.heading }}</DropdownMenuLabel>
            <MenuEntries :entries="entry.items" :scope="scope" @select="emit('select', $event)" />
        </DropdownMenuGroup>
        <DropdownMenuSub v-else-if="entry.kind === 'submenu'">
            <DropdownMenuSubTrigger class="ui-option ui-state-layer ui-focus-ring" @pointerleave.capture="preserveSubmenuFocus">
                <Icon v-if="entry.icon" :name="entry.icon" size="small" /><span class="ui-menu-label">{{ entry.label }}</span><Icon name="forward" size="small" />
            </DropdownMenuSubTrigger>
            <DropdownMenuPortal><div v-bind="scope" class="ui-overlay-scope"><DropdownMenuSubContent class="ui-popup" :side-offset="4">
                <MenuEntries :entries="entry.items" :scope="scope" @select="emit('select', $event)" />
            </DropdownMenuSubContent></div></DropdownMenuPortal>
        </DropdownMenuSub>
        <DropdownMenuItem v-else :disabled="entry.disabled" class="ui-option ui-state-layer ui-focus-ring" :data-variant="entry.variant" @select="emit('select', entry.value)">
            <Icon v-if="entry.icon" :name="entry.icon" size="small" /><span class="ui-menu-label">{{ entry.label }}<span v-if="entry.hint" class="ui-menu-hint" data-hint>{{ entry.hint }}</span></span>
        </DropdownMenuItem>
    </template>
</template>
