<script setup lang="ts">
import {createApp, h, nextTick, onBeforeUnmount, ref, watch, type App} from "vue"
import TranscriptImage from "./ui/TranscriptImage.vue"
import {enhanceCodeBlocks} from "./codeCopy"
import {parseQuestionSet} from "../questions"
import {questionBlocks} from "../composables/questionBlocks"

const props = defineProps<{html: string; container: string; text?: string | null}>()
const root = ref<HTMLElement | null>(null)
let mounted: App[] = []
let generation = 0
function clear() {
    for (const app of mounted) app.unmount()
    mounted = []
}
watch(() => [props.html, props.container, props.text], async () => {
    const current = ++generation
    clear()
    await nextTick()
    if (current !== generation || !root.value) return
    // Rebuild the server-rendered source before applying DOM enhancements again.
    root.value.innerHTML = props.html
    mounted.push(...enhanceCodeBlocks(root.value))
    const questions = props.text ? parseQuestionSet(props.text) : null
    if (questions) questions.questions.forEach((_, index) => questionBlocks(root.value!, questions, index))
    for (const image of root.value.querySelectorAll<HTMLImageElement>("img[data-container-image]")) {
        const path = image.dataset.containerImage!
        const target = document.createElement("span")
        image.replaceWith(target)
        const query = new URLSearchParams({path, inline: "true"})
        const url = `/api/containers/${encodeURIComponent(props.container)}/files/raw?${query}`
        const app = createApp({render: () => h(TranscriptImage, {url, alt: image.alt || path})})
        app.mount(target)
        mounted.push(app)
    }
}, {immediate: true, flush: "pre"})
onBeforeUnmount(() => { generation++; clear() })
</script>

<template>
    <div ref="root" class="prose" v-html="html" />
</template>
