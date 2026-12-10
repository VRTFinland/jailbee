<script setup lang="ts">
// Groups recurse within one menu level.
import {useId} from "vue"
import {DropdownMenuItem, DropdownMenuGroup, DropdownMenuLabel, DropdownMenuSeparator, DropdownMenuRadioGroup, DropdownMenuRadioItem} from "reka-ui"
import {showUnavailable} from "../../menuFeedback"
import Icon from "./Icon.vue"
import MenuRow from "./MenuRow.vue"
import type {MenuEntry} from "./menuTree"

defineProps<{entries: MenuEntry[]; scope: Record<string, string>; expanded?: string}>()
const id = useId()
const emit = defineEmits<{select: [value: string]; enter: [entry: Extract<MenuEntry, {kind: 'submenu'}>, origin: HTMLElement]}>()
function key(entry: MenuEntry, index: number) {
    return entry.kind === "group" ? `group:${index}` : entry.kind === "submenu" ? `submenu:${entry.label}` : `item:${entry.value}`
}
</script>

<template>
    <template v-for="(entry, index) in entries" :key="key(entry, index)">
        <DropdownMenuSeparator v-if="index > 0 && (entry.kind === 'group' || entries[index - 1]!.kind === 'group')" class="ui-menu-divider" />
        <DropdownMenuGroup v-if="entry.kind === 'group' && entry.quick" class="ui-menu-quick-actions" aria-label="Quick actions">
            <DropdownMenuItem v-for="item in entry.items" as-child :key="key(item, index)" :aria-disabled="(item.kind === 'item' || !item.kind) && item.disabled || undefined" :data-disabled="(item.kind === 'item' || !item.kind) && item.disabled || undefined" @keydown="(item.kind === 'item' || !item.kind) && item.disabled && ['Enter', ' '].includes($event.key) && showUnavailable(item.hint)" @pointerup="(item.kind === 'item' || !item.kind) && item.disabled && $event.pointerType === 'touch' && showUnavailable(item.hint)" class="ui-menu-quick-chip ui-state-layer ui-focus-ring" :aria-label="'label' in item ? ((!item.kind || item.kind === 'item') && item.hotkey ? `${item.label} · ${item.hotkey}` : item.label) : undefined" :title="!item.kind || item.kind === 'item' ? `${item.label}${item.hotkey ? ` · ${item.hotkey}` : ''}${item.hint ? ` — ${item.hint}` : ''}` : undefined" :data-hotkey="!item.kind || item.kind === 'item' ? item.hotkey : undefined" @select="(item.kind === 'item' || !item.kind) && (item.disabled ? $event.preventDefault() : emit('select', item.value))">
                <div :aria-describedby="(item.kind === 'item' || !item.kind) && item.disabled && item.hint ? `${id}-quick-${index}-${item.value}` : undefined" :aria-disabled="(item.kind === 'item' || !item.kind) && item.disabled || undefined" :data-disabled="(item.kind === 'item' || !item.kind) && item.disabled ? '' : undefined"><template v-if="item.kind === 'item' || !item.kind"><Icon v-if="item.icon" :name="item.icon" size="small" /><span v-if="item.shortTitle" class="ui-menu-quick-title">{{ item.shortTitle }}</span><span v-if="item.label.match(/\((\d+) pending\)/)?.[1]" class="ui-menu-quick-badge" aria-hidden="true">{{ item.label.match(/\((\d+) pending\)/)?.[1] }}</span><span v-if="item.disabled && item.hint" :id="`${id}-quick-${index}-${item.value}`" hidden>{{ item.hint }}</span></template></div>
            </DropdownMenuItem>
        </DropdownMenuGroup>
        <template v-else-if="entry.kind === 'group' && entry.selected !== undefined">
            <MenuRow :id="`${id}-choice-${index}`" heading :heading-semantics="false">{{ entry.heading }}</MenuRow>
            <DropdownMenuRadioGroup class="ui-menu-choice-group" :aria-labelledby="`${id}-choice-${index}`" :model-value="entry.selected">
                <template v-for="item in entry.items" :key="key(item, index)">
                    <DropdownMenuRadioItem v-if="!item.kind || item.kind === 'item'" class="ui-option ui-state-layer ui-focus-ring" :value="item.value" @select="emit('select', item.value)">{{ item.label }}</DropdownMenuRadioItem>
                </template>
            </DropdownMenuRadioGroup>
        </template>
        <DropdownMenuGroup v-else-if="entry.kind === 'group'" :aria-labelledby="entry.heading ? `${id}-group-${index}` : undefined">
            <DropdownMenuLabel v-if="entry.heading" :id="`${id}-group-${index}`" as-child><MenuRow heading :heading-semantics="false">{{ entry.heading }}</MenuRow></DropdownMenuLabel>
            <MenuEntries :entries="entry.items" :scope="scope" :expanded="expanded" @select="emit('select', $event)" @enter="(entry, origin) => emit('enter', entry, origin)" />
        </DropdownMenuGroup>
        <DropdownMenuItem v-else-if="entry.kind === 'submenu'" class="ui-option ui-state-layer ui-focus-ring" :data-submenu="entry.label" :data-hotkey="entry.hotkey" aria-haspopup="menu" :aria-expanded="expanded === entry.label" @select.prevent @click="emit('enter', entry, $event.currentTarget as HTMLElement)">
            <Icon v-if="entry.icon" :name="entry.icon" size="small" /><span class="ui-menu-label">{{ entry.label }}</span><span class="ui-menu-key"><kbd v-if="entry.hotkey" aria-hidden="true">{{ entry.hotkey }}</kbd></span><span class="ui-menu-chevron"><Icon name="forward" size="small" /></span>
        </DropdownMenuItem>
        <DropdownMenuItem v-else as-child class="ui-option ui-state-layer ui-focus-ring" :aria-disabled="entry.disabled || undefined" :data-disabled="entry.disabled || undefined" :title="entry.hint" @keydown="entry.disabled && ['Enter', ' '].includes($event.key) && showUnavailable(entry.hint)" @pointerup="entry.disabled && $event.pointerType === 'touch' && showUnavailable(entry.hint)" :data-hotkey="entry.hotkey" :data-variant="entry.variant" @select="entry.disabled ? $event.preventDefault() : emit('select', entry.value)">
            <div :aria-label="entry.description ? entry.label : undefined" :aria-describedby="entry.description ? `${id}-description-${index}` : entry.disabled && entry.hint ? `${id}-item-${index}` : undefined" :aria-disabled="entry.disabled || undefined" :data-disabled="entry.disabled ? '' : undefined"><Icon v-if="entry.icon" :name="entry.icon" size="small" /><span class="ui-menu-label">{{ entry.label }}<small v-if="entry.description" :id="`${id}-description-${index}`" class="ui-menu-description">{{ entry.description }}</small></span><span class="ui-menu-key"><kbd v-if="entry.hotkey" aria-hidden="true">{{ entry.hotkey }}</kbd></span><span class="ui-menu-chevron" /><span v-if="entry.disabled && entry.hint" :id="`${id}-item-${index}`" hidden>{{ entry.hint }}</span></div>
        </DropdownMenuItem>
    </template>
</template>


<style scoped>
.ui-menu-description { display: block; color: var(--md-on-surface-variant); font-size: var(--md-type-body-small-size); white-space: normal; }
</style>
