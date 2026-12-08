<script setup lang="ts">
import {computed} from 'vue'
import type {ContainerCardData} from '../../protocol'
import Icon from './Icon.vue'
const props = defineProps<{pr: NonNullable<ContainerCardData['pr']>}>()
const emit = defineEmits<{navigate: []}>()
const url = computed(() => props.pr.slug ? `https://github.com/${props.pr.slug}/pull/${props.pr.number}` : null)
</script>
<template>
    <component :is="url ? 'a' : 'span'" class="metric pr" :data-pr-state="pr.state ?? undefined" :href="url ?? undefined" :target="url ? '_blank' : undefined" :rel="url ? 'noopener noreferrer' : undefined" :title="`Pull request #${pr.number}: ${pr.state ?? 'state unknown'}`" :aria-label="`Pull request ${pr.number}: ${pr.state ?? 'state unknown'}`" @click.stop="url && emit('navigate')"><Icon name="merge" size="small" />#{{ pr.number }}</component>
</template>
<style scoped>
.metric { display: inline-flex; align-items: center; gap: var(--md-space-4); }
.pr { background: var(--md-indicator-surface); color: var(--md-indicator-pr); text-decoration: none; }
a.pr:hover { text-decoration: underline; }
.pr[data-pr-state="open"] { color: var(--md-indicator-positive); }
.pr[data-pr-state="draft"] { color: var(--md-on-surface-variant); }
.pr[data-pr-state="closed"] { color: var(--md-indicator-negative); }
@scope ([data-theme="eink"]) to ([data-theme]) { .pr[data-pr-state="draft"] { color: var(--md-indicator-pr); } }
@scope ([data-profile="eink"]) to ([data-profile]) { .pr[data-pr-state="draft"] { color: var(--md-indicator-pr); } }
</style>
