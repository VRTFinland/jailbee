<script setup lang="ts">
import {ref} from "vue"
import {DropdownMenuRoot, DropdownMenuTrigger, DropdownMenuPortal, DropdownMenuContent} from "reka-ui"
import {useOverlayScope} from "./overlayScope"
import MenuEntries from "./MenuEntries.vue"
import type {MenuEntry} from "./menuTree"

export type {MenuItem, MenuEntry} from "./menuTree"
defineProps<{label: string; items: MenuEntry[]}>()
defineEmits<{select: [value: string]}>()
const open = defineModel<boolean>("open", {default: false})
const anchor = ref<HTMLElement>()
const scope = useOverlayScope(anchor, open)
</script>

<template>
    <span ref="anchor">
        <DropdownMenuRoot v-model:open="open">
            <DropdownMenuTrigger as-child><slot name="trigger" /></DropdownMenuTrigger>
            <DropdownMenuPortal>
                <div v-if="open" v-bind="scope" class="ui-overlay-scope">
                    <DropdownMenuContent :aria-label="label" :aria-labelledby="undefined" class="ui-popup" :side-offset="4" align="end" loop>
                        <MenuEntries :entries="items" :scope="scope" @select="$emit('select', $event)" />
                    </DropdownMenuContent>
                </div>
            </DropdownMenuPortal>
        </DropdownMenuRoot>
    </span>
</template>

<style src="./state-layer.css"></style>
<style src="./overlays.css"></style>
