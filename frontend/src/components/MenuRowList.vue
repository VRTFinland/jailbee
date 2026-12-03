<script setup lang="ts">
// A menu tree drawn as flat rows inside the quick settings panel: headings,
// dividers where `Menu` draws them, and submenu rows that drill in instead of
// opening a popup (the panel pages on e-ink and fits a phone).
import {showUnavailable} from "../menuFeedback"
import Icon from "./ui/Icon.vue"
import MenuRow from "./ui/MenuRow.vue"
import type {FlatMenuRow} from "./ui/menuTree"

withDefaults(defineProps<{
    rows: FlatMenuRow[]
    /** Draw a divider before the first row (it follows other panel content). */
    leadingDivider?: boolean
    /** Extra attributes for item rows, by item value. */
    itemAttrs?: Record<string, Record<string, string>>
    /** A trailing count or hint for item rows, by item value. */
    itemBadges?: Record<string, string>
}>(), {leadingDivider: false, itemAttrs: () => ({}), itemBadges: () => ({})})
defineEmits<{select: [value: string]; open: [label: string]}>()
</script>

<template>
    <template v-for="(row, index) in rows" :key="`${row.kind}:${row.kind === 'item' ? row.entry.value : row.label}:${index}`">
        <div v-if="row.kind === 'quick'" class="ui-menu-quick-actions" :data-divider="row.divider || (index === 0 && leadingDivider) || undefined" role="group" :aria-label="row.label">
            <button v-for="item in row.items" :key="item.value" type="button" class="ui-menu-quick-chip ui-state-layer ui-focus-ring" :aria-disabled="item.disabled || undefined" :tabindex="item.disabled ? -1 : undefined" :data-disabled="item.disabled || undefined" :aria-label="item.label" :title="item.hint || item.label" :data-hotkey="item.hotkey" @click="item.disabled ? showUnavailable(item.hint) : $emit('select', item.value)">
                <Icon v-if="item.icon" :name="item.icon" size="small" /><span>{{ item.label.replace(/ \(\d+ pending\)$/, '') }}</span><span v-if="itemBadges[item.value] || item.label.match(/\((\d+) pending\)/)?.[1]" class="ui-menu-quick-badge" aria-hidden="true">{{ itemBadges[item.value] || item.label.match(/\((\d+) pending\)/)?.[1] }}</span><kbd v-if="item.hotkey" aria-hidden="true">{{ item.hotkey }}</kbd>
            </button>
        </div>
        <MenuRow v-else-if="row.kind === 'heading'" class="menu-row" heading :section-start="row.divider || (index === 0 && leadingDivider)">{{ row.label }}</MenuRow>
        <MenuRow v-else-if="row.kind === 'submenu'" action type="button" class="menu-row submenu-row" :icon="row.entry.icon" :data-submenu="row.label" :data-hotkey="row.entry.hotkey"
            :section-start="row.divider || (index === 0 && leadingDivider)" @click="$emit('open', row.label)">
            <span class="ui-menu-label">{{ row.label }}</span><span class="ui-menu-key"><kbd v-if="row.entry.hotkey" aria-hidden="true">{{ row.entry.hotkey }}</kbd></span><span class="ui-menu-chevron"><Icon name="forward" size="small" /></span>
        </MenuRow>
        <MenuRow v-else action type="button" class="menu-row" :icon="row.entry.icon" :aria-disabled="row.entry.disabled || undefined" :tabindex="row.entry.disabled ? -1 : undefined" :data-disabled="row.entry.disabled || undefined" :title="row.entry.hint" :data-variant="row.entry.variant" :data-hotkey="row.entry.hotkey"
            :section-start="row.divider || (index === 0 && leadingDivider)" v-bind="itemAttrs[row.entry.value]" @click="row.entry.disabled ? showUnavailable(row.entry.hint) : $emit('select', row.entry.value)"><span class="ui-menu-label">{{ row.label }}</span><span v-if="itemBadges[row.entry.value]" class="menu-badge">{{ itemBadges[row.entry.value] }}</span><span class="ui-menu-key"><kbd v-if="row.entry.hotkey" aria-hidden="true">{{ row.entry.hotkey }}</kbd></span><span class="ui-menu-chevron" /></MenuRow>
    </template>
</template>

<style scoped>
.menu-badge { color: var(--md-on-surface-variant); font-size: var(--md-type-label-small-size); }
</style>
