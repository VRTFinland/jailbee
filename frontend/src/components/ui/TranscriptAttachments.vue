<script setup lang="ts">
import {computed} from "vue"
import StatusChip from "./StatusChip.vue"
import TranscriptHtml from "../TranscriptHtml.vue"
import {attachmentPaths, splitAttachments} from "../../attachments"
import {useRoute, useRouter} from "vue-router"

const props = defineProps<{html: string; text?: string | null}>()
const route = useRoute()
const router = useRouter()
function href(path: string) {
    return router.resolve({query: {...route.query, file: undefined, line: undefined, attachment: path}, hash: route.hash}).href
}
function open(event: MouseEvent, path: string) {
    if (event.defaultPrevented || event.button !== 0 || event.ctrlKey || event.metaKey || event.shiftKey || event.altKey) return
    event.preventDefault()
    void router.push({query: {...route.query, file: undefined, line: undefined, attachment: path}, hash: route.hash})
}

// Only plain trailing paragraph text can be upload lines; code and other markup stay literal.
const content = computed(() => {
    const doc = new DOMParser().parseFromString(props.html, "text/html")
    const paragraph = doc.body.lastElementChild
    const names: string[] = []
    if (paragraph?.tagName === "P" && paragraph.lastChild?.nodeType === Node.TEXT_NODE && !paragraph.querySelector("br")) {
        const textNodes = doc.createTreeWalker(paragraph, NodeFilter.SHOW_TEXT)
        let text = ""
        let textNode: Node | null
        while ((textNode = textNodes.nextNode())) {
            const value = textNode.textContent ?? ""
            text += textNode.parentElement?.closest("code") ? "\0".repeat(value.length) : value
        }
        const parsed = splitAttachments(text)
        text = parsed.text
        names.push(...parsed.names)
        if (names.length && props.text) {
            const sourceNames = splitAttachments(props.text).names
            if (sourceNames.length === names.length) names.splice(0, names.length, ...sourceNames)
        }
        if (names.length) {
            const walker = doc.createTreeWalker(paragraph, NodeFilter.SHOW_TEXT)
            let remaining = text.length
            let node: Node | null
            while ((node = walker.nextNode())) {
                const length = node.textContent?.length ?? 0
                if (remaining <= length) {
                    const range = doc.createRange()
                    range.setStart(node, remaining)
                    range.setEnd(paragraph, paragraph.childNodes.length)
                    range.deleteContents()
                    break
                }
                remaining -= length
            }
            if (!paragraph.textContent) paragraph.remove()
        }
    }
    const paths = props.text ? attachmentPaths(props.text) : []
    return {html: names.length ? doc.body.innerHTML : props.html, names, paths: paths.length === names.length ? paths : []}
})
</script>

<template>
    <TranscriptHtml v-if="content.html" class="prose" :html="content.html" />
    <div v-if="content.names.length" class="attachments" aria-label="Attachments">
        <template v-for="(name, index) in content.names" :key="index">
            <a v-if="content.paths[index]" :href="href(content.paths[index]!)" @click="open($event, content.paths[index]!)"><StatusChip status="unknown" :label="name" /></a>
            <StatusChip v-else status="unknown" :label="name" />
        </template>
    </div>
</template>

<style scoped>
.attachments {
    display: flex;
    flex-wrap: wrap;
    gap: var(--md-space-4);
    margin-top: var(--md-space-8);
}
</style>
