<script setup lang="ts">
import {computed} from 'vue'
import type {CardGit, SyncTargetKind} from '../../protocol'
import type {IconName} from './material-symbols/paths'
import Icon from './Icon.vue'

const props = withDefaults(defineProps<{git: CardGit; variant?: 'target' | 'host'}>(), {variant: 'target'})
const icons: Record<SyncTargetKind, IconName> = {host: 'call-split', orchestrator: 'hub', pr: 'merge'}
const sync = computed(() => props.variant === 'host'
    ? {kind: 'host' as const, fallback: false, ahead: props.git.host_ahead ?? null, behind: props.git.host_behind ?? null, diff: null, ref: props.git.host_ref_label ?? 'vs host branch'}
    : {kind: props.git.target ?? null, fallback: !!props.git.fallback, ahead: props.git.ahead, behind: props.git.behind, diff: props.git.diff ?? null, ref: props.git.ref_label ?? null})
const label = computed(() => `Git${sync.value.ref ? ` ${sync.value.ref}` : ''}: ahead ${sync.value.ahead ?? 'unavailable'}, behind ${sync.value.behind ?? 'unavailable'}${sync.value.diff ? `, diff ${sync.value.diff}` : ''}`)
</script>

<template>
    <span class="metric sync" :data-sync="sync.kind ?? undefined" :data-fallback="sync.fallback || undefined" :title="sync.ref ?? undefined" :aria-label="label"><template v-if="sync.kind"><Icon :name="icons[sync.kind]" size="small" /><span v-if="sync.fallback" class="sync-fallback">?</span></template><span class="git-ahead">↑{{ sync.ahead ?? '?' }}</span> <span class="git-behind">↓{{ sync.behind ?? '?' }}</span><span v-if="sync.diff" class="git-diff">{{ sync.diff === 'clean' ? '✓' : sync.diff }}</span></span>
</template>

<style scoped>
.metric { display: inline-flex; align-items: center; gap: var(--md-space-4); }
.sync { flex-wrap: wrap; min-width: 0; max-width: 100%; }
.git-diff { white-space: nowrap; min-width: 0; max-width: 100%; overflow: hidden; text-overflow: ellipsis; }
.git-ahead, .git-behind { background: var(--md-indicator-surface); }
.git-ahead { color: var(--md-indicator-git-ahead); }
.git-behind { color: var(--md-indicator-git-behind); }
.sync-fallback { color: var(--md-on-surface-variant); }
</style>
