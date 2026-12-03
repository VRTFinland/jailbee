<script setup lang="ts">
// A menu tree drawn as flat rows inside the quick settings panel: headings,
// dividers where `Menu` draws them, and submenu rows that drill in instead of
// opening a popup (the panel pages on e-ink and fits a phone).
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
        <MenuRow v-if="row.kind === 'heading'" class="menu-row" heading :section-start="row.divider || (index === 0 && leadingDivider)">{{ row.label }}</MenuRow>
        <MenuRow v-else-if="row.kind === 'submenu'" action type="button" class="menu-row submenu-row" :icon="row.entry.icon" :data-submenu="row.label" :data-hotkey="row.entry.hotkey"
            :section-start="row.divider || (index === 0 && leadingDivider)" @click="$emit('open', row.label)">
            <span class="submenu-label">{{ row.label }}</span><kbd v-if="row.entry.hotkey" aria-hidden="true">{{ row.entry.hotkey }}</kbd><Icon name="forward" size="small" />
        </MenuRow>
        <MenuRow v-else action type="button" class="menu-row" :icon="row.entry.icon" :disabled="row.entry.disabled" :data-variant="row.entry.variant" :data-hotkey="row.entry.hotkey"
            :section-start="row.divider || (index === 0 && leadingDivider)" v-bind="itemAttrs[row.entry.value]" @click="$emit('select', row.entry.value)"><span v-if="row.entry.hint" class="menu-text">{{ row.label }}<span class="ui-menu-hint" data-hint>{{ row.entry.hint }}</span></span><template v-else>{{ row.label }}</template><kbd v-if="row.entry.hotkey" aria-hidden="true">{{ row.entry.hotkey }}</kbd><span v-if="itemBadges[row.entry.value]" class="menu-badge">{{ itemBadges[row.entry.value] }}</span></MenuRow>
    </template>
</template>

<style scoped>
.submenu-label { flex: 1; min-width: 0; }
.menu-badge { margin-left: auto; color: var(--md-on-surface-variant); font-size: var(--md-type-label-small-size); }
</style>
