<script setup lang="ts">
// The bottom panel's top-edge strip: a 3px context fill and, once the prompt
// cache is cooling or cold, its icon. No text; the detail is a tooltip.
import {computed, ref, useId} from 'vue'
import type {CacheState, CardContext} from '../../protocol'
import {compactNumber, contextPercent} from './context'
import {exactAge} from './status'

const props = defineProps<{context: CardContext | null; cache?: CacheState | null; cacheAge?: number | null; profile?: string | null; model?: string | null}>()
const open = ref(false)
const id = useId()
const percent = computed(() => props.context ? contextPercent(props.context) : null)
const contextText = computed(() => props.context?.context_window
    ? `Context ${compactNumber(props.context.context_tokens)} / ${compactNumber(props.context.context_window)} · ${percent.value} % · ${props.context.context_level}`
    : '')
const idle = computed(() => props.cacheAge == null ? '' : exactAge(props.cacheAge))
const cacheText = computed(() => !props.cache ? '' : props.cache === 'warm' || !idle.value ? `Cache ${props.cache}` : `Cache ${props.cache} · idle ${idle.value}`)
const label = computed(() => props.cache && props.cache !== 'warm' && idle.value ? `${contextText.value}. Cache ${props.cache}, idle ${idle.value}` : cacheText.value ? `${contextText.value}. ${cacheText.value}` : contextText.value)
const icon = computed(() => props.cache === 'cooling' ? '⧗' : props.cache === 'cold' ? '❆' : '')
</script>
<template>
    <div v-if="(context?.context_window && context.context_window > 0) || model" class="context-strip" @keydown.esc="open = false">
        <div v-if="context?.context_window" class="context-bar" role="progressbar" aria-label="Context usage" aria-valuemin="0" aria-valuemax="100" :aria-valuenow="Math.min(100, percent ?? 0)" :aria-valuetext="label" tabindex="0" :data-level="context.context_level" :data-cache="cache || undefined" @click="open = !open" @mouseenter="open = true" @mouseleave="open = false" @focus="open = true" @blur="open = false">
            <div class="context-track"><div class="context-fill" :style="{width: `${Math.min(100, percent ?? 0)}%`}" /></div>
            <span v-if="icon" class="cache-icon" aria-hidden="true">{{ icon }}</span>
        </div>
        <span v-if="model" class="runner-label"><span v-if="profile" class="runner-profile">{{ profile }} · </span>{{ model }}</span>
        <div v-if="open" :id="id" class="context-tooltip" role="tooltip"><span>{{ contextText }}</span> <span v-if="cacheText">{{ cacheText }}</span></div>
    </div>
</template>
<style scoped>
.context-strip { --strip-icon: var(--md-type-label-small-size); position: relative; height: var(--md-space-12); display: flex; align-items: center; }
.runner-label { flex: none; font-size: var(--md-type-label-small-size); line-height: 1; padding-right: var(--md-space-8); }
@media (width < 600px) { .runner-profile { display: none; } }
.context-bar { flex: 1; min-width: 0; display: flex; align-items: center; gap: var(--md-space-4); height: 100%; padding-inline: var(--md-space-12); cursor: default; }
.context-track { flex: 1; height: calc(var(--md-space-4) * .75); border-radius: var(--md-shape-full); background: color-mix(in srgb, var(--md-on-surface) 12%, transparent); overflow: hidden; }
.context-fill { height: 100%; background: var(--md-primary); pointer-events: none; }
.context-bar[data-level="warn"] .context-fill { background: var(--md-indicator-load-mid); }
.context-bar[data-level="high"] .context-fill { background: var(--md-indicator-load-hi); }
.cache-icon { width: var(--strip-icon); font-size: var(--strip-icon); line-height: 1; text-align: center; }
[data-cache="cooling"] .context-fill { background: var(--md-cache-cooling); }
[data-cache="cooling"] .cache-icon { color: var(--md-cache-cooling); }
[data-cache="cold"] .context-track { background: var(--md-cache-cold); }
[data-cache="cold"] .context-fill { background: var(--md-cache-cold); }
[data-cache="cold"] .cache-icon { color: var(--md-cache-cold); }
/* E-ink does not rely on colour: a plain fill, cooling dashed, cold on a hatched track. */
[data-profile="eink"] .context-track, [data-theme="eink"] .context-track { height: var(--md-space-4); background: var(--md-surface); outline: 1px solid var(--md-on-surface); }
[data-profile="eink"] .context-fill, [data-theme="eink"] .context-fill { background: var(--md-on-surface); }
[data-profile="eink"] [data-cache="cooling"] .context-fill, [data-theme="eink"] [data-cache="cooling"] .context-fill { background: repeating-linear-gradient(90deg, var(--md-on-surface) 0 3px, var(--md-surface) 3px 5px); }
[data-profile="eink"] [data-cache="cold"] .context-track, [data-theme="eink"] [data-cache="cold"] .context-track { background: repeating-linear-gradient(90deg, var(--md-on-surface) 0 1px, var(--md-surface) 1px 3px); }
[data-profile="eink"] [data-cache="cold"] .cache-icon, [data-theme="eink"] [data-cache="cold"] .cache-icon, [data-profile="eink"] [data-cache="cooling"] .cache-icon, [data-theme="eink"] [data-cache="cooling"] .cache-icon { color: var(--md-on-surface); }
.context-tooltip { position: absolute; right: var(--md-space-8); bottom: calc(var(--md-space-12) + var(--md-space-4)); z-index: var(--md-layer-popover); max-width: 16rem; padding: var(--md-space-8); background: var(--md-surface-container-high); color: var(--md-on-surface); box-shadow: var(--md-elevation-level-2); font-size: var(--md-type-label-medium-size); }
.context-tooltip > span { display: block; }
[data-profile="eink"] .context-tooltip, [data-theme="eink"] .context-tooltip { background: var(--md-surface); color: var(--md-on-surface); border: 1px solid var(--md-on-surface); box-shadow: none; }
</style>
