<script setup lang="ts">
// One in-place menu level; groups recurse without creating another popup.
import {DropdownMenuItem, DropdownMenuGroup, DropdownMenuLabel, DropdownMenuSeparator} from "reka-ui"
import {showUnavailable} from "../../menuFeedback"
import Icon from "./Icon.vue"
import type {MenuEntry} from "./menuTree"

defineProps<{entries: MenuEntry[]; scope: Record<string, string>}>()
const emit = defineEmits<{select: [value: string]; enter: [entry: Extract<MenuEntry, {kind: 'submenu'}>]} >()
function key(entry: MenuEntry, index: number) {
    return entry.kind === "group" ? `group:${index}` : entry.kind === "submenu" ? `submenu:${entry.label}` : `item:${entry.value}`
}
</script>

<template>
    <template v-for="(entry, index) in entries" :key="key(entry, index)">
        <DropdownMenuSeparator v-if="index > 0 && (entry.kind === 'group' || entries[index - 1]!.kind === 'group')" class="ui-menu-divider" />
        <DropdownMenuGroup v-if="entry.kind === 'group' && entry.quick" class="ui-menu-quick-actions" aria-label="Quick actions">
            <DropdownMenuItem v-for="item in entry.items" :key="key(item, index)" :disabled="item.kind === 'item' || !item.kind ? item.disabled : true" @pointerup="(item.kind === 'item' || !item.kind) && item.disabled && showUnavailable(item.hint)" class="ui-menu-quick-chip ui-state-layer ui-focus-ring" :aria-label="'label' in item ? ((!item.kind || item.kind === 'item') && item.hotkey ? `${item.label} · ${item.hotkey}` : item.label) : undefined" :title="!item.kind || item.kind === 'item' ? item.hint || (item.hotkey ? `${item.label} · ${item.hotkey}` : item.label) : undefined" :data-hotkey="!item.kind || item.kind === 'item' ? item.hotkey : undefined" @select="(item.kind === 'item' || !item.kind) && (item.disabled ? ($event.preventDefault(), showUnavailable(item.hint)) : emit('select', item.value))">
                <template v-if="item.kind === 'item' || !item.kind"><Icon v-if="item.icon" :name="item.icon" size="small" /><span v-if="item.label.match(/\((\d+) pending\)/)?.[1]" class="ui-menu-quick-badge" aria-hidden="true">{{ item.label.match(/\((\d+) pending\)/)?.[1] }}</span></template>
            </DropdownMenuItem>
        </DropdownMenuGroup>
        <DropdownMenuGroup v-else-if="entry.kind === 'group'">
            <DropdownMenuLabel v-if="entry.heading" class="ui-menu-heading">{{ entry.heading }}</DropdownMenuLabel>
            <MenuEntries :entries="entry.items" :scope="scope" @select="emit('select', $event)" @enter="emit('enter', $event)" />
        </DropdownMenuGroup>
        <DropdownMenuItem v-else-if="entry.kind === 'submenu'" class="ui-option ui-state-layer ui-focus-ring" :data-submenu="entry.label" :data-hotkey="entry.hotkey" @select.prevent="emit('enter', entry)">
            <Icon v-if="entry.icon" :name="entry.icon" size="small" /><span class="ui-menu-label">{{ entry.label }}</span><span class="ui-menu-key"><kbd v-if="entry.hotkey" aria-hidden="true">{{ entry.hotkey }}</kbd></span><span class="ui-menu-chevron"><Icon name="forward" size="small" /></span>
        </DropdownMenuItem>
        <DropdownMenuItem v-else class="ui-option ui-state-layer ui-focus-ring" :disabled="entry.disabled" :title="entry.hint" @pointerup="entry.disabled && showUnavailable(entry.hint)" :data-hotkey="entry.hotkey" :data-variant="entry.variant" @select="entry.disabled ? ($event.preventDefault(), showUnavailable(entry.hint)) : emit('select', entry.value)">
            <Icon v-if="entry.icon" :name="entry.icon" size="small" /><span class="ui-menu-label">{{ entry.label }}</span><span class="ui-menu-key"><kbd v-if="entry.hotkey" aria-hidden="true">{{ entry.hotkey }}</kbd></span><span class="ui-menu-chevron" />
        </DropdownMenuItem>
    </template>
</template>

