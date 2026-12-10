<script setup lang="ts">
import {computed} from 'vue'
import {outputLines} from './commandOutput'
defineOptions({inheritAttrs: false})
const props = defineProps<{text: string; diff?: boolean; collapsed?: boolean; progress?: boolean}>()
function parts(text: string): {text: string; url?: string}[] {
    if (!props.progress) return [{text}]
    return text.split(/(https:\/\/[^\s<>"']+)/g).filter(Boolean).flatMap(part => {
        if (!part.startsWith('https://')) return [{text: part}]
        const url = part.replace(/[.,;!?]+$/, '')
        if (url === part) return [{text: part, url}]
        return [{text: url, url}, {text: part.slice(url.length)}]
    })
}
const lines = computed(() => {
    const parsed = outputLines(props.text, !!props.diff)
    if (!props.collapsed) return parsed
    while (parsed.length > 1 && !parsed.at(-1)!.spans.length) parsed.pop()
    return parsed.slice(-3)
})
</script>
<template>
    <pre v-bind="$attrs" class="ui-command-output" :data-progress-output="progress || undefined"><template v-for="(line, index) in lines" :key="index"><span :class="line.kind"><span v-for="(span, part) in line.spans" :key="part" :class="span.classes"><template v-for="(piece, n) in parts(span.text)" :key="n"><a v-if="piece.url" :href="piece.url" target="_blank" rel="noopener noreferrer">{{ piece.text }}</a><template v-else>{{ piece.text }}</template></template></span></span>{{ index < lines.length - 1 ? '\n' : '' }}</template></pre>
</template>
<style scoped>
.ui-command-output[data-progress-output] { background: var(--md-command-output-surface); color: var(--md-command-output-ink); }
.ui-command-output[data-progress-output] a { color: var(--md-command-output-link); }
.ui-command-output { font-family: var(--md-font-mono); font-size: var(--font-size-code); line-height: var(--md-type-body-small-line-height); white-space: pre-wrap; overflow-wrap: anywhere; max-height: 40dvh; overflow: auto; background: var(--md-indicator-surface); color: var(--md-on-surface); padding: var(--md-space-8); border-radius: var(--md-shape-small); }
.ui-output-black, .ui-output-white { color: inherit; }
.ui-output-red { color: var(--md-indicator-negative); }
.ui-output-green { color: var(--md-indicator-positive); }
.ui-output-yellow { color: var(--md-indicator-caution); }
.ui-output-blue { color: var(--md-indicator-git-ahead); }
.ui-output-magenta { color: var(--md-indicator-pr); }
.ui-output-cyan { color: var(--md-indicator-network); }
.ui-output-bg-black, .ui-output-bg-white { background: var(--md-surface-container-highest); }
.ui-output-bg-red { background: var(--md-error-container); }
.ui-output-bg-green, .ui-output-bg-blue { background: var(--md-primary-container); }
.ui-output-bg-yellow { background: var(--md-phase-job-container); }
.ui-output-bg-magenta, .ui-output-bg-cyan { background: var(--md-phase-autostart-container); }
.ui-output-bold { font-weight: var(--md-type-emphasis-weight); }
@scope ([data-profile="eink"]) to ([data-profile]) {
    .ui-command-output { color: var(--md-indicator-load-ok); }
    [class*="ui-output-bg-"] { background: var(--md-indicator-surface); }
}
</style>
