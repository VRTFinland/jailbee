<script setup lang="ts">
import {computed} from 'vue'
import type {CardGit, SyncTargetKind} from '../../protocol'
import type {IconName} from './material-symbols/paths'
import Icon from './Icon.vue'
import {compactNumber} from './context'
import {syncLabel} from './sync'

/** `fixed` is the counts alone for a card's Git cell, whose own target names and explains them. */
const props = defineProps<{git: CardGit; fixed?: boolean}>()
const icons: Record<SyncTargetKind, IconName> = {host: 'call-split', orchestrator: 'hub', pr: 'merge'}
const sync = computed(() => ({kind: props.git.target ?? null, fallback: !!props.git.fallback, ahead: props.git.ahead, behind: props.git.behind, diff: props.git.diff ?? null, ref: props.git.ref_label ?? null}))
const label = computed(() => syncLabel(props.git))
const figure = (count: number | null) => props.git.applicable === false ? '—' : count === null ? '?' : compactNumber(count)
</script>

<template>
    <span v-if="fixed" class="fixed-sync" aria-hidden="true"><Icon v-if="sync.kind" :name="icons[sync.kind]" size="extra-small" /><span v-if="sync.fallback" class="sync-fallback">?</span><span class="git-ahead" :data-zero="git.ahead === 0 || undefined">↑{{ figure(sync.ahead) }}</span><span class="git-behind" :data-zero="git.behind === 0 || undefined">↓{{ figure(sync.behind) }}</span></span>
    <span v-else class="metric sync" :data-sync="sync.kind ?? undefined" :data-fallback="sync.fallback || undefined" :title="sync.ref ?? undefined" :aria-label="label"><template v-if="sync.kind"><Icon :name="icons[sync.kind]" size="small" /><span v-if="sync.fallback" class="sync-fallback">?</span></template><span class="git-ahead">↑{{ sync.ahead ?? '?' }}</span> <span class="git-behind">↓{{ sync.behind ?? '?' }}</span><span v-if="sync.diff" class="git-diff">{{ sync.diff === 'clean' ? '✓' : sync.diff }}</span></span>
</template>

<style scoped>
.metric { display: inline-flex; align-items: center; gap: var(--md-space-4); }
.sync { flex-wrap: wrap; min-width: 0; max-width: 100%; }
.git-diff { white-space: nowrap; min-width: 0; max-width: 100%; overflow: hidden; text-overflow: ellipsis; }
.git-ahead, .git-behind { background: var(--md-indicator-surface); }
.git-ahead { color: var(--md-indicator-git-ahead); }
.git-behind { color: var(--md-indicator-git-behind); }
.sync-fallback { color: var(--md-on-surface-variant); }
.fixed-sync { display: flex; flex-wrap: wrap; align-items: center; justify-content: center; align-content: center; column-gap: var(--md-space-4); min-width: 0; font-size: var(--md-container-card-count); line-height: 1.1; white-space: nowrap; }
.fixed-sync > svg { flex: none; }
.fixed-sync > [data-zero] { background: none; color: var(--md-outline); }
</style>
