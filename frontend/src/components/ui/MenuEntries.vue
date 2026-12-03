<script setup lang="ts">
// One in-place menu level; groups recurse without creating another popup.
import {DropdownMenuItem, DropdownMenuGroup, DropdownMenuLabel, DropdownMenuSeparator} from "reka-ui"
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
        <DropdownMenuGroup v-if="entry.kind === 'group' && entry.quick" class="quick-actions" aria-label="Quick actions">
            <DropdownMenuItem v-for="item in entry.items" :key="key(item, index)" :disabled="item.kind === 'item' || !item.kind ? item.disabled : true" class="quick-chip ui-state-layer ui-focus-ring" @select="(item.kind === 'item' || !item.kind) && emit('select', item.value)">
                <template v-if="item.kind === 'item' || !item.kind"><Icon v-if="item.icon" :name="item.icon" size="small" /><span>{{ item.label.replace(/ \(\d+ pending\)$/, '') }}</span><span v-if="item.label.match(/\((\d+) pending\)/)?.[1]">{{ item.label.match(/\((\d+) pending\)/)?.[1] }}</span></template>
            </DropdownMenuItem>
        </DropdownMenuGroup>
        <DropdownMenuGroup v-else-if="entry.kind === 'group'">
            <DropdownMenuLabel v-if="entry.heading" class="ui-menu-heading">{{ entry.heading }}</DropdownMenuLabel>
            <MenuEntries :entries="entry.items" :scope="scope" @select="emit('select', $event)" @enter="emit('enter', $event)" />
        </DropdownMenuGroup>
        <DropdownMenuItem v-else-if="entry.kind === 'submenu'" class="ui-option ui-state-layer ui-focus-ring" :data-submenu="entry.label" :data-hotkey="entry.hotkey" @select.prevent="emit('enter', entry)">
            <Icon v-if="entry.icon" :name="entry.icon" size="small" /><span class="ui-menu-label">{{ entry.label }}</span><span class="ui-menu-key"><kbd v-if="entry.hotkey" aria-hidden="true">{{ entry.hotkey }}</kbd></span><span class="ui-menu-chevron"><Icon name="forward" size="small" /></span>
        </DropdownMenuItem>
        <DropdownMenuItem v-else :disabled="entry.disabled" class="ui-option ui-state-layer ui-focus-ring" :data-hotkey="entry.hotkey" :data-variant="entry.variant" @select="emit('select', entry.value)">
            <Icon v-if="entry.icon" :name="entry.icon" size="small" /><span class="ui-menu-label">{{ entry.label }}<span v-if="entry.hint" class="ui-menu-hint" data-hint>{{ entry.hint }}</span></span><span class="ui-menu-key"><kbd v-if="entry.hotkey" aria-hidden="true">{{ entry.hotkey }}</kbd></span><span class="ui-menu-chevron" />
        </DropdownMenuItem>
    </template>
</template>

<style scoped>
.quick-actions { display: flex; flex-wrap: wrap; gap: var(--md-space-8); padding: var(--md-space-8); }
.quick-chip { display: flex; align-items: center; gap: var(--md-space-4); min-height: var(--md-target-min); padding: 0 var(--md-space-8); border-radius: var(--md-shape-small); background: var(--md-surface-container-highest); color: var(--md-on-surface); cursor: pointer; }
.quick-chip[data-disabled] { opacity: var(--md-disabled-content-opacity); }
</style>
