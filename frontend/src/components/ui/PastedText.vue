<script setup lang="ts">
import {computed} from "vue"
import Button from "./Button.vue"

const props = defineProps<{html: string}>()
const open = defineModel<boolean>("open", {default: false})
const lines = computed(() => {
    const document = new DOMParser().parseFromString(props.html, "text/html")
    const text = document.body.textContent ?? ""
    return (text.endsWith("\n") ? text.slice(0, -1) : text).split("\n")
})
const remaining = computed(() => Math.max(0, lines.value.length - 3))
const text = computed(() => (open.value ? lines.value : lines.value.slice(0, 3)).join("\n"))
</script>

<template>
    <section class="pasted-text">
        <div class="pasted-label">Pasted text</div>
        <pre class="pasted-body" :class="{'pasted-preview': remaining > 0 && !open}">{{ text }}</pre>
        <Button v-if="remaining" variant="text" :aria-expanded="open" @click="open = !open">
            {{ open ? 'Show less' : `Show ${remaining} more ${remaining === 1 ? 'line' : 'lines'}` }}
        </Button>
    </section>
</template>

<style scoped>
.pasted-text { min-width: 0; max-width: 100%; margin-block: var(--md-space-8); }
.pasted-label { color: var(--md-on-surface-variant); font-size: var(--md-type-label-small-size); }
.pasted-body { margin: 0; overflow-wrap: anywhere; white-space: pre-wrap; color: var(--md-on-surface-variant); font: inherit; font-family: var(--md-font-mono); }
.pasted-preview { mask-image: linear-gradient(to bottom, var(--md-on-surface) 70%, transparent); }
</style>
