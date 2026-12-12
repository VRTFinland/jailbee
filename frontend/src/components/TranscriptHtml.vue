<script setup lang="ts">
import {nextTick, onBeforeUnmount, ref, watch, type App} from "vue"
import {enhanceCodeBlocks} from "./codeCopy"

const props = defineProps<{html: string}>()
const root = ref<HTMLElement>()
let apps: App[] = []
let generation = 0
function clear() { apps.forEach(app => app.unmount()); apps = [] }
watch(() => props.html, async () => {
    const current = ++generation
    clear()
    await nextTick()
    if (current === generation && root.value) apps = enhanceCodeBlocks(root.value)
}, {immediate: true, flush: "pre"})
onBeforeUnmount(() => { generation++; clear() })
</script>

<template><div ref="root" v-html="html" /></template>
