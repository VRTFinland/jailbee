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
        <div v-if="row.kind === 'quick'" class="quick-actions" role="group" :aria-label="row.label">
            <button v-for="item in row.items" :key="item.value" type="button" class="quick-chip ui-state-layer ui-focus-ring" :disabled="item.disabled" :title="item.hint || item.label" :data-hotkey="item.hotkey" @click="$emit('select', item.value)">
                <Icon v-if="item.icon" :name="item.icon" size="small" /><span>{{ item.label.replace(/ \(\d+ pending\)$/, '') }}</span><span v-if="itemBadges[item.value] || item.label.match(/\((\d+) pending\)/)?.[1]" class="menu-badge">{{ itemBadges[item.value] || item.label.match(/\((\d+) pending\)/)?.[1] }}</span>
            </button>
        </div>
        <MenuRow v-else-if="row.kind === 'heading'" class="menu-row" heading :section-start="row.divider || (index === 0 && leadingDivider)">{{ row.label }}</MenuRow>
        <MenuRow v-else-if="row.kind === 'submenu'" action type="button" class="menu-row submenu-row" :icon="row.entry.icon" :data-submenu="row.label" :data-hotkey="row.entry.hotkey"
            :section-start="row.divider || (index === 0 && leadingDivider)" @click="$emit('open', row.label)">
            <span class="ui-menu-label">{{ row.label }}</span><span class="ui-menu-key"><kbd v-if="row.entry.hotkey" aria-hidden="true">{{ row.entry.hotkey }}</kbd></span><span class="ui-menu-chevron"><Icon name="forward" size="small" /></span>
        </MenuRow>
        <MenuRow v-else action type="button" class="menu-row" :icon="row.entry.icon" :disabled="row.entry.disabled" :data-variant="row.entry.variant" :data-hotkey="row.entry.hotkey"
            :section-start="row.divider || (index === 0 && leadingDivider)" v-bind="itemAttrs[row.entry.value]" @click="$emit('select', row.entry.value)"><span class="ui-menu-label">{{ row.label }}<span v-if="row.entry.hint" class="ui-menu-hint" data-hint>{{ row.entry.hint }}</span></span><span v-if="itemBadges[row.entry.value]" class="menu-badge">{{ itemBadges[row.entry.value] }}</span><span class="ui-menu-key"><kbd v-if="row.entry.hotkey" aria-hidden="true">{{ row.entry.hotkey }}</kbd></span><span class="ui-menu-chevron" /></MenuRow>
    </template>
</template>

<style scoped>
.quick-actions { display: flex; flex-wrap: wrap; gap: var(--md-space-8); padding: var(--md-space-8); }
.quick-chip { display: flex; align-items: center; gap: var(--md-space-4); min-height: var(--md-target-min); padding: 0 var(--md-space-8); border: 0; border-radius: var(--md-shape-small); background: var(--md-surface-container-highest); color: var(--md-on-surface); cursor: pointer; }
.quick-chip:disabled { opacity: var(--md-disabled-content-opacity); }
.menu-badge { color: var(--md-on-surface-variant); font-size: var(--md-type-label-small-size); }
</style>
