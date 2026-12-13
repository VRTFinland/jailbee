<script setup lang="ts">
import {onBeforeUnmount, ref} from "vue"
import IconButton from "./ui/IconButton.vue"
import Icon from "./ui/Icon.vue"

const props = defineProps<{block: HTMLElement}>()
const copied = ref(false)
let timer: ReturnType<typeof setTimeout> | undefined
async function copy() {
    const text = props.block.textContent ?? ""
    try {
        if (!navigator.clipboard?.writeText) throw new Error("Clipboard unavailable")
        await navigator.clipboard.writeText(text)
    } catch {
        const focused = document.activeElement instanceof HTMLElement ? document.activeElement : null
        const field = document.createElement("textarea")
        field.value = text
        field.style.position = "fixed"
        field.style.opacity = "0"
        document.body.append(field)
        field.select()
        let success = false
        try { success = document.execCommand("copy") } catch { /* Clipboard is unavailable. */ }
        field.remove()
        focused?.focus()
        if (!success) return
    }
    copied.value = true
    clearTimeout(timer)
    timer = setTimeout(() => { copied.value = false }, 1500)
}
onBeforeUnmount(() => clearTimeout(timer))
</script>

<template>
    <span class="code-copy-control">
        <IconButton icon="content-copy" :label="copied ? 'Copied' : 'Copy code'" variant="tonal" @click="copy">
            <span v-if="copied" class="copy-feedback"><Icon name="check" size="small" /> Copied</span>
        </IconButton>
        <span class="copy-status" role="status">{{ copied ? 'Copied' : '' }}</span>
    </span>
</template>

<style>
.code-copy-block { position: relative; }
.code-copy-control { position: absolute; top: 0; right: 0; z-index: var(--md-layer-raised); }
.copy-status { position: absolute; width: 1px; height: 1px; padding: 0; margin: -1px; overflow: hidden; clip-path: inset(50%); white-space: nowrap; }
.copy-feedback { position: absolute; right: var(--md-target-min); white-space: nowrap; padding: var(--md-space-4); background: var(--md-surface-container-high); color: var(--md-on-surface); }
@media (hover: hover) and (pointer: fine) {
    .code-copy-control { opacity: 0; }
    .code-copy-block:hover .code-copy-control, .code-copy-block:focus-within .code-copy-control { opacity: 1; }
}
</style>
