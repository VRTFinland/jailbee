<script setup lang="ts">
import {computed} from 'vue'
import {outputLines, proposalRows} from './commandOutput'
import ListRow from './ListRow.vue'
defineOptions({inheritAttrs: false})
const props = defineProps<{text: string; diff?: boolean; collapsed?: boolean; outbox?: boolean}>()
const proposals = computed(() => props.outbox && !props.collapsed ? proposalRows(props.text) : null)
const lines = computed(() => {
    const parsed = outputLines(props.text, !!props.diff)
    if (!props.collapsed) return parsed
    while (parsed.length > 1 && !parsed.at(-1)!.spans.length) parsed.pop()
    return parsed.slice(-3)
})
</script>
<template>
    <ul v-if="proposals" v-bind="$attrs" class="ui-output-list" aria-label="Outbox proposals"><ListRow v-for="(proposal, index) in proposals" :key="index" :title="proposal.title" :secondary="[proposal.state, proposal.detail].filter(Boolean).join(' · ')" wrap /><li v-if="!proposals.length">No proposals</li></ul>
    <pre v-else v-bind="$attrs" class="ui-command-output"><template v-for="(line, index) in lines" :key="index"><span :class="line.kind"><span v-for="(span, part) in line.spans" :key="part" :class="span.classes">{{ span.text }}</span></span>{{ index < lines.length - 1 ? '\n' : '' }}</template></pre>
</template>
<style scoped>
.ui-output-list { list-style: none; padding: 0; display: grid; gap: var(--md-space-8); }
.ui-command-output { font-family: var(--md-font-mono); font-size: var(--md-type-body-small-size); line-height: var(--md-type-body-small-line-height); white-space: pre-wrap; overflow-wrap: anywhere; max-height: 40dvh; overflow: auto; background: var(--md-indicator-surface); color: var(--md-on-surface); padding: var(--md-space-8); border-radius: var(--md-shape-small); }
.ui-output-black, .ui-output-white { color: inherit; }
.ui-output-red, .ui-output-removed { color: var(--md-indicator-load-hi); }
.ui-output-green, .ui-output-added { color: var(--md-indicator-load-ok); }
.ui-output-yellow { color: var(--md-indicator-load-mid); }
.ui-output-blue, .ui-output-hunk { color: var(--md-indicator-git-ahead); }
.ui-output-magenta { color: var(--md-indicator-pr); }
.ui-output-cyan { color: var(--md-indicator-network); }
.ui-output-bg-black, .ui-output-bg-white { background: var(--md-surface-container-highest); }
.ui-output-bg-red { background: var(--md-error-container); }
.ui-output-bg-green, .ui-output-bg-blue { background: var(--md-primary-container); }
.ui-output-bg-yellow { background: var(--md-phase-job-container); }
.ui-output-bg-magenta, .ui-output-bg-cyan { background: var(--md-phase-autostart-container); }
.ui-output-bold, .ui-output-heading { font-weight: var(--md-type-emphasis-weight); }
@scope ([data-profile="eink"]) to ([data-profile]) {
    .ui-command-output { color: var(--md-indicator-load-ok); }
    [class*="ui-output-bg-"] { background: var(--md-indicator-surface); }
}
</style>
