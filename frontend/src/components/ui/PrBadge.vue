<script setup lang="ts">
import {computed} from 'vue'
import type {ContainerCardData} from '../../protocol'
import Icon from './Icon.vue'
import type {IconName} from './material-symbols/paths'
import {prLink} from './prLink'
const props = defineProps<{pr: NonNullable<ContainerCardData['pr']>
    /** Only the mark, inside a target that names it and carries the link. */
    plain?: boolean}>()
/** The state's own shape, so that it does not rest on colour. */
const ICONS: Record<string, IconName> = {open: 'fork', draft: 'commit', merged: 'merge', closed: 'close'}
const emit = defineEmits<{navigate: []}>()
const url = computed(() => props.plain ? null : prLink(props.pr))
function opened(event: MouseEvent) { event.stopPropagation(); if (url.value) emit('navigate') }
</script>
<template>
    <component :is="url ? 'a' : 'span'" class="metric pr" :data-pr-state="pr.state ?? undefined" :href="url ?? undefined" :target="url ? '_blank' : undefined" :rel="url ? 'noopener noreferrer' : undefined" :title="plain ? undefined : `Pull request #${pr.number}: ${pr.state ?? 'state unknown'}`" :aria-hidden="plain || undefined" :aria-label="plain ? undefined : `Pull request ${pr.number}: ${pr.state ?? 'state unknown'}`" v-on="plain ? {} : {click: opened}"><Icon :name="ICONS[pr.state ?? ''] ?? 'question'" :size="plain ? 'extra-small' : 'small'" />#{{ pr.number }}</component>
</template>
<style scoped>
.metric { display: inline-flex; align-items: center; gap: var(--md-space-4); }
.metric[aria-hidden] { gap: var(--md-container-card-inset); }
.pr { background: var(--md-indicator-surface); color: var(--md-indicator-pr); text-decoration: none; }
.pr:not([data-pr-state]) { color: var(--md-on-surface-variant); }
a.pr:hover { text-decoration: underline; }
.pr[data-pr-state="open"] { color: var(--md-indicator-positive); }
.pr[data-pr-state="draft"] { color: var(--md-on-surface-variant); }
.pr[data-pr-state="closed"] { color: var(--md-indicator-negative); }
@scope ([data-theme="eink"]) to ([data-theme]) { .pr[data-pr-state="draft"] { color: var(--md-indicator-pr); } }
@scope ([data-profile="eink"]) to ([data-profile]) { .pr[data-pr-state="draft"] { color: var(--md-indicator-pr); } }
</style>
