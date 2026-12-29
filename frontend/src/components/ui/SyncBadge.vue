<script setup lang="ts">
import {computed} from 'vue'
import type {CardGit, SyncTargetKind} from '../../protocol'
import type {IconName} from './material-symbols/paths'
import Icon from './Icon.vue'
import {compactNumber} from './context'

const props = withDefaults(defineProps<{git: CardGit; variant?: 'target' | 'host'; fixed?: boolean}>(), {variant: 'target'})
const icons: Record<SyncTargetKind, IconName> = {host: 'call-split', orchestrator: 'hub', pr: 'merge'}
const sync = computed(() => props.variant === 'host'
    ? {kind: 'host' as const, fallback: false, ahead: props.git.host_ahead ?? null, behind: props.git.host_behind ?? null, diff: null, ref: props.git.host_ref_label ?? 'vs host branch'}
    : {kind: props.git.target ?? null, fallback: !!props.git.fallback, ahead: props.git.ahead, behind: props.git.behind, diff: props.git.diff ?? null, ref: props.git.ref_label ?? null})
const label = computed(() => `Git${sync.value.ref ? ` ${sync.value.ref}` : ''}: ahead ${sync.value.ahead ?? 'unavailable'}, behind ${sync.value.behind ?? 'unavailable'}${sync.value.diff ? `, diff ${sync.value.diff}` : ''}`)
const figure = (count: number | null) => count === null ? '?' : compactNumber(count)
function compactDelta(digits: string) {
    const value = Number(digits)
    return value < 1e9 ? compactNumber(value)
        : `${digits[0]}.${digits[1]}e${digits.length - 1}`
}
const delta = computed(() => {
    if (sync.value.diff === 'clean') return ['+0', '−0']
    const match = sync.value.diff?.match(/^\+(\d+)\s+-(\d+)$/)
    return match ? [`+${compactDelta(match[1]!)}`, `−${compactDelta(match[2]!)}`] : null
})
</script>

<template>
    <span v-if="fixed" class="fixed-sync" :data-sync="sync.kind ?? undefined" :data-fallback="sync.fallback || undefined" :title="label" :aria-label="label">
        <span class="fixed-sync-line"><Icon v-if="sync.kind" :name="icons[sync.kind]" size="extra-small" /><span v-if="sync.fallback" class="sync-fallback">?</span><span class="git-ahead">↑{{ figure(sync.ahead) }}</span><span class="git-behind">↓{{ figure(sync.behind) }}</span></span>
        <span class="fixed-sync-line fixed-delta"><span>Δ</span><span v-if="delta" class="signed-delta"><span>{{ delta[0] }}</span><span>{{ delta[1] }}</span></span><span v-else class="git-diff">{{ variant === 'host' ? '—' : sync.diff ?? '?' }}</span></span>
    </span>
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
.fixed-sync { display: grid; grid-template-rows: repeat(2, minmax(0, 1fr)); height: 100%; }
.fixed-sync-line { display: flex; align-items: center; gap: var(--md-container-card-inset); min-width: 0; white-space: nowrap; }
.fixed-sync-line > svg { flex: none; }
.fixed-delta { line-height: 1.1; }
.signed-delta { display: flex; flex-wrap: wrap; column-gap: var(--md-space-4); min-width: 0; }
.signed-delta > span { white-space: nowrap; }
</style>
