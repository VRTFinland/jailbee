<script setup lang="ts">
import {nextTick, onBeforeUnmount, ref, watch} from "vue"
import {enhanceCodeBlocks} from "./codeCopy"

const props = defineProps<{html: string}>()
const root = ref<HTMLElement>()
let apps: (() => void)[] = []
let generation = 0
function clear() { apps.forEach(dispose => dispose()); apps = [] }
watch(() => props.html, async () => {
    const current = ++generation
    clear()
    await nextTick()
    if (current === generation && root.value) apps = enhanceCodeBlocks(root.value)
}, {immediate: true, flush: "pre"})
onBeforeUnmount(() => { generation++; clear() })
</script>

<template><div ref="root" v-html="html" /></template>
