<script setup lang="ts">
import {computed} from "vue"
import StatusChip from "./StatusChip.vue"

const props = defineProps<{html: string; text?: string | null}>()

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
        const line = /(?:^|\n)\[attachment: \/tmp\/jailbee-uploads\/[^/\]\n]+\/\d+-[0-9a-f]{8}-([^/\]\n]+)\]$/
        let match: RegExpMatchArray | null
        while ((match = text.match(line))) {
            names.unshift(match[1]!)
            text = text.slice(0, match.index)
        }
        if (names.length && props.text) {
            const sourceNames: string[] = []
            let source = props.text
            let sourceMatch: RegExpMatchArray | null
            while ((sourceMatch = source.match(line))) {
                sourceNames.unshift(sourceMatch[1]!)
                source = source.slice(0, sourceMatch.index)
            }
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
    return {html: names.length ? doc.body.innerHTML : props.html, names}
})
</script>

<template>
    <div v-if="content.html" class="prose" v-html="content.html" />
    <div v-if="content.names.length" class="attachments" aria-label="Attachments">
        <StatusChip v-for="(name, index) in content.names" :key="index" status="unknown" :label="name" />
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
