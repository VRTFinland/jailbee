<script setup lang="ts">
import {computed, ref} from "vue"
import {DropdownMenuRoot, DropdownMenuTrigger, DropdownMenuPortal, DropdownMenuContent,
    DropdownMenuItem, DropdownMenuGroup, DropdownMenuLabel, DropdownMenuSub,
    DropdownMenuSubTrigger, DropdownMenuSubContent} from "reka-ui"
import IconButton from "./IconButton.vue"
import Icon from "./Icon.vue"
import {useOverlayScope} from "./overlayScope"

export interface ActionMenuItem {id: string; label: string; section: string; danger: boolean}
const props = defineProps<{label: string; items: ActionMenuItem[]}>()
defineEmits<{select: [id: string]}>()
const open = defineModel<boolean>("open", {default: false})
const anchor = ref<HTMLElement>()
const scope = useOverlayScope(anchor, open)
function preserveSubmenuFocus(event: PointerEvent) {
    // Reka's deferred item-leave focus reset can close an already entered portal.
    // Let the next item or outside interaction move focus instead.
    if ((event.currentTarget as HTMLElement).getAttribute('aria-expanded') === 'true') event.stopImmediatePropagation()
}
const groups = computed(() => [...new Set(props.items.map(item => item.section.split('/')[0]!))].map(section => {
    const items = props.items.filter(item => item.section.split('/')[0] === section)
    return {
        section, items: items.filter(item => !item.section.includes('/')),
        children: [...new Set(items.filter(item => item.section.includes('/')).map(item => item.section.split('/')[1]!))]
            .map(label => ({label, items: items.filter(item => item.section === `${section}/${label}`)})),
        submenu: !["Lifecycle", "Git"].includes(section),
    }
}))
</script>

<template>
    <span ref="anchor" @click.stop @pointerdown.stop>
        <DropdownMenuRoot v-model:open="open">
            <DropdownMenuTrigger as-child><IconButton icon="menu" :label="label" /></DropdownMenuTrigger>
            <DropdownMenuPortal>
                <div v-if="open" v-bind="scope" class="ui-overlay-scope">
                    <DropdownMenuContent :aria-label="label" :aria-labelledby="undefined" class="ui-popup" :side-offset="4" align="end" loop>
                        <template v-for="group in groups" :key="group.section">
                            <DropdownMenuSub v-if="group.submenu">
                                <DropdownMenuSubTrigger class="ui-option ui-state-layer ui-focus-ring" @pointerleave.capture="preserveSubmenuFocus">{{ group.section }}<Icon name="forward" size="small" /></DropdownMenuSubTrigger>
                                <DropdownMenuPortal><div v-bind="scope" class="ui-overlay-scope"><DropdownMenuSubContent class="ui-popup" :side-offset="4">
                                    <DropdownMenuItem v-for="item in group.items" :key="item.id" class="ui-option ui-state-layer ui-focus-ring" :data-variant="item.danger ? 'danger' : undefined" @select="$emit('select', item.id)">{{ item.label }}</DropdownMenuItem>
                                    <DropdownMenuSub v-for="child in group.children" :key="child.label">
                                        <DropdownMenuSubTrigger class="ui-option ui-state-layer ui-focus-ring" @pointerleave.capture="preserveSubmenuFocus">{{ child.label }}<Icon name="forward" size="small" /></DropdownMenuSubTrigger>
                                        <DropdownMenuPortal><div v-bind="scope" class="ui-overlay-scope"><DropdownMenuSubContent class="ui-popup" :side-offset="4">
                                            <DropdownMenuItem v-for="item in child.items" :key="item.id" class="ui-option ui-state-layer ui-focus-ring" :data-variant="item.danger ? 'danger' : undefined" @select="$emit('select', item.id)">{{ item.label }}</DropdownMenuItem>
                                        </DropdownMenuSubContent></div></DropdownMenuPortal>
                                    </DropdownMenuSub>
                                </DropdownMenuSubContent></div></DropdownMenuPortal>
                            </DropdownMenuSub>
                            <DropdownMenuGroup v-else>
                                <DropdownMenuLabel class="action-section">{{ group.section }}</DropdownMenuLabel>
                                <DropdownMenuItem v-for="item in group.items" :key="item.id" class="ui-option ui-state-layer ui-focus-ring" :data-variant="item.danger ? 'danger' : undefined" @select="$emit('select', item.id)">{{ item.label }}</DropdownMenuItem>
                            </DropdownMenuGroup>
                        </template>
                    </DropdownMenuContent>
                </div>
            </DropdownMenuPortal>
        </DropdownMenuRoot>
    </span>
</template>

<style src="./state-layer.css"></style>
<style src="./overlays.css"></style>
<style scoped>
.action-section { padding: var(--md-space-8) var(--md-space-16) var(--md-space-4); color: var(--md-on-surface-variant); font-size: var(--md-type-label-small-size); font-weight: var(--md-type-label-small-weight); }
</style>
