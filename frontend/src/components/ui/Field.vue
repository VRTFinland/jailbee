<script setup lang="ts">
import {ref, watch} from "vue"
import FieldFrame from "./FieldFrame.vue"

defineOptions({inheritAttrs: false})
const props = withDefaults(defineProps<{
    id?: string
    label: string
    help?: string
    error?: string
    type?: "text" | "password" | "email" | "search" | "url"
    disabled?: boolean
    multiline?: boolean
    autoGrow?: boolean
    hideLabel?: boolean
}>(), {type: "text", help: undefined, error: undefined, disabled: false})
const value = defineModel<string>({default: ""})
const textarea = ref<HTMLTextAreaElement | null>(null)
function resize() {
    const field = textarea.value
    if (!props.autoGrow || !field) return
    // Reset before measuring so deleting text can shrink the field as well.
    field.style.height = 'auto'
    if (!value.value) return
    const style = getComputedStyle(field)
    const border = parseFloat(style.borderTopWidth) + parseFloat(style.borderBottomWidth)
    field.style.height = `${field.scrollHeight + border}px`
}
watch([value, () => props.autoGrow, textarea], resize, {flush: 'post'})
watch([textarea, () => props.autoGrow], ([field, autoGrow], _previous, onCleanup) => {
    if (!field) return
    if (!autoGrow) {
        field.style.height = ''
        return
    }
    if (typeof ResizeObserver === 'undefined') return
    let width = 0
    const observer = new ResizeObserver(([entry]) => {
        if (entry && entry.contentRect.width !== width) {
            width = entry.contentRect.width
            resize()
        }
    })
    observer.observe(field)
    onCleanup(() => observer.disconnect())
}, {flush: 'post'})
</script>

<template>
    <FieldFrame :id="id" :label="label" :hide-label="hideLabel" :help="help" :error="error" :class="$attrs.class" v-slot="{controlAttrs}">
        <textarea v-if="multiline" ref="textarea" v-model="value" v-bind="controlAttrs($attrs)" :disabled="disabled"
            :rows="autoGrow ? 1 : undefined" :class="{'ui-input-auto-grow': autoGrow}" class="ui-input ui-focus-ring" />
        <input v-else v-model="value" v-bind="controlAttrs($attrs)" :type="type" :disabled="disabled"
            class="ui-input ui-focus-ring" />
    </FieldFrame>
</template>

<style src="./state-layer.css"></style>
