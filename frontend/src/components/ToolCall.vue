<script setup lang="ts">
// Edit calls open by default; other calls fold to their summary. Opening
// fetches the arguments and shows them with the (possibly truncated) result.
// All HTML here is the server's sanitised rendering.
import {computed, onBeforeUnmount, onMounted, ref, watch} from "vue"
import type {EntryDetails} from "../composables/useEntryDetails"
import {settings} from "../settings"
import Button from "./ui/Button.vue"
import Disclosure from "./ui/Disclosure.vue"
import TranscriptImage from "./ui/TranscriptImage.vue"
import TranscriptHtml from "./TranscriptHtml.vue"
import type {ImageRef, RenderedSubagent, RenderedToolCall, RenderedToolResult} from "../protocol"

const props = withDefaults(
    defineProps<{
        call: RenderedToolCall
        timestampTitle?: string
        result: RenderedToolResult | null
        subagents?: RenderedSubagent[]
        /** The session this call belongs to; subagents link to their own view when given. */
        sessionRef?: {prefix: string; agent: string; sessionId: string}
        imageUrl?: (image: ImageRef) => string
        /** Fetches the arguments on first expand; without it they are not shown. */
        details?: EntryDetails
        /** A new request object opens this call without changing its defaults. */
        reveal?: object
    }>(),
    {subagents: () => [], sessionRef: undefined, details: undefined},
)

const isEdit = computed(() => ["Edit", "MultiEdit", "Write"].includes(props.call.name))
const defaultOpen = () => isEdit.value && settings.diffPreview !== "collapsed"
const open = ref(defaultOpen())
const showAll = ref(false)
const element = ref<HTMLElement>()
const nearViewport = ref(false)
const explicitlyOpened = ref(false)
let observer: IntersectionObserver | undefined
const input = computed(() => props.details?.content.value[props.call.id])
watch(() => settings.diffPreview, () => {
    open.value = defaultOpen()
    showAll.value = false
    explicitlyOpened.value = false
})
watch(() => props.call.id, () => {
    open.value = defaultOpen()
    showAll.value = false
    explicitlyOpened.value = false
})
watch([open, input, nearViewport, explicitlyOpened, () => props.call.id, () => props.details], ([expanded, html, near, explicit]) => {
    if (expanded && html === undefined && (near || explicit)) void props.details?.load(props.call.id)
}, {immediate: true})
function setOpen(value: boolean) {
    explicitlyOpened.value = value
    open.value = value
}
watch(() => props.reveal, request => { if (request) setOpen(true) }, {immediate: true})
onMounted(() => {
    if (typeof IntersectionObserver === "undefined") {
        nearViewport.value = true
        return
    }
    observer = new IntersectionObserver(entries => {
        nearViewport.value = entries.some(entry => entry.isIntersecting)
    }, {rootMargin: "400px"})
    if (element.value) observer.observe(element.value)
})
onBeforeUnmount(() => observer?.disconnect())

const diffPreview = computed(() => {
    const limit = settings.diffPreview
    if (!isEdit.value || !input.value || typeof limit !== "number") return null
    // Each line in the server's diff is a span; the file heading is not a line.
    const template = document.createElement("template")
    template.innerHTML = input.value
    const diff = template.content.querySelector("pre.tool-diff")
    if (!diff) return null
    const lines = [...diff.children].filter(line => !line.classList.contains("ui-output-heading"))
    if (lines.length <= limit) return null
    const last = lines[limit - 1]!
    while (last.nextSibling) last.nextSibling.remove()
    return {html: diff.outerHTML, remaining: lines.length - limit}
})
</script>

<template>
    <div ref="element" class="tool-call">
        <Disclosure :open="open" @update:open="setOpen" class="tool-summary" :title="timestampTitle" :label="props.call.description || props.call.summary" :detail="props.call.description ? props.call.summary : null" :error="props.result?.is_error" />
        <ul v-if="props.subagents.length" class="subagents">
            <li v-for="s in props.subagents" :key="s.id" class="tool-subagent">
                <router-link
                    v-if="props.sessionRef"
                    class="subagent-link"
                    :to="{name: 'subagent', params: {...props.sessionRef, agentId: s.agent_id}}"
                >
                    Subagent: {{ s.description || s.agent_id }}
                </router-link>
                <template v-else>Subagent: {{ s.description || s.agent_id }}</template>
                <span v-if="s.agent_type" class="muted">({{ s.agent_type }})</span>
            </li>
        </ul>
        <div v-if="open" class="tool-body">
            <template v-if="props.details">
                <div class="label">Input</div>
                <TranscriptHtml v-if="input !== undefined" class="tool-input" :html="!showAll && diffPreview ? diffPreview.html : input" />
                <p v-else-if="props.details.failed.value[props.call.id]" class="muted">The input could not be loaded.</p>
                <p v-else class="muted">Loading…</p>
                <Button v-if="diffPreview" variant="text" :aria-expanded="showAll" @click="showAll = !showAll">
                    {{ showAll ? "Show less" : `Show ${diffPreview.remaining} more lines` }}
                </Button>
            </template>
            <div class="label">Result</div>
            <div v-if="props.result" class="tool-result" :class="{error: props.result.is_error}">
                <TranscriptHtml :html="props.result.html" />
                <template v-if="props.imageUrl">
                    <TranscriptImage v-for="image in props.result.images" :key="`${image.block}:${image.nested}`" :url="props.imageUrl(image)" alt="Tool result image" />
                </template>
                <p v-if="props.result.truncated" class="muted truncated">
                    Truncated; the full result has {{ props.result.full_length }} characters.
                </p>
            </div>
            <p v-else class="muted">No result yet.</p>
        </div>
    </div>
</template>

<style scoped>
.tool-call {
    margin: var(--md-space-8) 0;
}
.subagents {
    list-style: none;
    margin: var(--md-space-4) 0 0;
    padding: 0 var(--md-space-16);
    font-size: var(--md-type-body-medium-size);
}
.tool-body {
    padding: var(--md-space-8) var(--md-space-16);
    border: 1px solid var(--md-outline-variant);
    border-top: none;
    background: var(--md-surface-container-low);
    border-radius: 0 0 var(--md-shape-medium) var(--md-shape-medium);
}
.label {
    font-size: var(--md-type-label-medium-size);
    text-transform: uppercase;
    letter-spacing: normal;
    color: var(--md-on-surface-variant);
    margin-top: var(--md-space-8);
}
.tool-input :deep(pre),
.tool-result :deep(pre) {
    margin: var(--md-space-4) 0;
    font-family: var(--md-font-mono);
    font-size: var(--md-type-body-small-size);
    white-space: pre-wrap;
    word-break: break-word;
    max-height: 24rem;
    overflow: auto;
}
.tool-input :deep(.tool-diff) {
    max-height: none;
}
.tool-input :deep(.tool-diff .ui-output-added),
.tool-input :deep(.tool-diff .ui-output-removed),
.tool-input :deep(.tool-diff .ui-output-hunk) {
    background: var(--md-indicator-surface);
}
.tool-result.error :deep(pre) {
    color: var(--md-error);
}
.muted {
    color: var(--md-on-surface-variant);
}
.truncated {
    font-size: var(--md-type-body-small-size);
    margin: 0;
}
</style>
