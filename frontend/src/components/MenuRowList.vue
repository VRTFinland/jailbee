<script setup lang="ts">
// One level of a menu tree drawn as flat rows inside an anchored dialog.
import {useId} from "vue"
import {showUnavailable} from "../menuFeedback"
import Icon from "./ui/Icon.vue"
import MenuRow from "./ui/MenuRow.vue"
import MenuSubmenuRow from "./ui/MenuSubmenuRow.vue"
import type {FlatMenuRow} from "./ui/menuTree"

const id = useId()
withDefaults(defineProps<{
    rows: FlatMenuRow[]
    /** Draw a divider before the first row (it follows other panel content). */
    leadingDivider?: boolean
    /** Extra attributes for item rows, by item value. */
    itemAttrs?: Record<string, Record<string, string>>
    expanded?: string
}>(), {leadingDivider: false, itemAttrs: () => ({})})
defineEmits<{select: [value: string, origin?: HTMLElement]; open: [entry: Extract<FlatMenuRow, {kind: 'submenu'}>['entry'], origin: HTMLElement]}>()
</script>

<template>
    <template v-for="(row, index) in rows" :key="`${row.kind}:${row.kind === 'item' ? row.entry.value : row.label}:${index}`">
        <div v-if="row.kind === 'quick'" class="ui-menu-quick-actions" :data-divider="row.divider || (index === 0 && leadingDivider) || undefined" role="group" :aria-label="row.label">
            <button v-for="item in row.items" :key="item.value" type="button" class="ui-menu-quick-chip ui-state-layer ui-focus-ring" :aria-describedby="item.disabled && item.hint ? `${id}-quick-${index}-${item.value}` : undefined" :aria-disabled="item.disabled || undefined" :data-disabled="item.disabled || undefined" :aria-label="item.hotkey ? `${item.label} · ${item.hotkey}` : item.label" :title="`${item.label}${item.hotkey ? ` · ${item.hotkey}` : ''}${item.hint ? ` — ${item.hint}` : ''}`" :data-hotkey="item.hotkey" @pointerup="item.disabled && $event.pointerType === 'touch' && showUnavailable(item.hint)" @keydown="item.disabled && ['Enter', ' '].includes($event.key) && showUnavailable(item.hint)" @click="!item.disabled && $emit('select', item.value)">
                <Icon v-if="item.icon" :name="item.icon" size="small" /><span v-if="item.shortTitle" class="ui-menu-quick-title">{{ item.shortTitle }}</span><span v-if="item.label.match(/\((\d+) pending\)/)?.[1]" class="ui-menu-quick-badge" aria-hidden="true">{{ item.label.match(/\((\d+) pending\)/)?.[1] }}</span><span v-if="item.disabled && item.hint" :id="`${id}-quick-${index}-${item.value}`" hidden>{{ item.hint }}</span>
            </button>
        </div>
        <MenuRow v-else-if="row.kind === 'heading'" class="menu-row" heading :section-start="row.divider || (index === 0 && leadingDivider)">{{ row.label }}</MenuRow>
        <MenuSubmenuRow v-else-if="row.kind === 'submenu'" class="menu-row submenu-row" :label="row.label" :icon="row.entry.icon" :hotkey="row.entry.hotkey"
            :section-start="row.divider || (index === 0 && leadingDivider)" :expanded="expanded === row.label" @open="origin => $emit('open', row.entry, origin)" />
        <MenuSubmenuRow v-else-if="itemAttrs[row.entry.value]?.['data-submenu']" class="menu-row submenu-row" :label="row.label" :icon="row.entry.icon" :hotkey="row.entry.hotkey"
            :section-start="row.divider || (index === 0 && leadingDivider)" :expanded="itemAttrs[row.entry.value]?.['aria-expanded'] === 'true'" v-bind="itemAttrs[row.entry.value]"
            @open="origin => $emit('select', row.entry.value, origin)" />
        <MenuRow v-else action type="button" class="menu-row" :icon="row.entry.icon" :aria-describedby="row.entry.disabled && row.entry.hint ? `${id}-item-${index}` : undefined" :aria-disabled="row.entry.disabled || undefined" :data-disabled="row.entry.disabled || undefined" :title="row.entry.hint" :data-variant="row.entry.variant" :data-hotkey="row.entry.hotkey"
            :section-start="row.divider || (index === 0 && leadingDivider)" v-bind="itemAttrs[row.entry.value]" @pointerup="row.entry.disabled && $event.pointerType === 'touch' && showUnavailable(row.entry.hint)" @keydown="row.entry.disabled && ['Enter', ' '].includes($event.key) && showUnavailable(row.entry.hint)" @click="!row.entry.disabled && $emit('select', row.entry.value, $event.currentTarget as HTMLElement)"><span class="ui-menu-label">{{ row.label }}</span><span class="ui-menu-key"><kbd v-if="row.entry.hotkey" aria-hidden="true">{{ row.entry.hotkey }}</kbd></span><span class="ui-menu-chevron" /><span v-if="row.entry.disabled && row.entry.hint" :id="`${id}-item-${index}`" hidden>{{ row.entry.hint }}</span></MenuRow>
    </template>
</template>
