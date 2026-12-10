<script setup lang="ts">
import type {CardExceptions} from '../../protocol'
import Icon from './Icon.vue'
import {compactLeft, looseLabel, mountLabel} from './exceptions'
const props = defineProps<{exceptions: CardExceptions; name: string; kind?: 'loose' | 'mounts' | 'egress' | 'network'; section?: string; fallback?: string; displayOnly?: boolean}>()
const emit = defineEmits<{navigate: [event: MouseEvent]}>()
function sectionRoute(section: string) { return {name: 'container', params: {name: props.name}, query: {section: props.section ?? section}} }
</script>
<template>
            <router-link v-if="!displayOnly && (!kind || kind === 'loose' || kind === 'network') && exceptions.loose" :to="sectionRoute('attention')" custom v-slot="{href, navigate}"><a :href="href" class="exception loose ui-focus-ring" @click.stop="emit('navigate', $event); navigate($event)" data-exception="loose" :title="`Network loose, ${looseLabel(exceptions)}`" :aria-label="`Network loose, ${looseLabel(exceptions)}`"><Icon name="globe" size="small" />{{ exceptions.loose_seconds_left === null ? '∞' : compactLeft(exceptions.loose_seconds_left) }}</a></router-link>
            <router-link v-if="!displayOnly && (!kind || kind === 'mounts') && exceptions.mounts.some(m => m.attached)" :to="sectionRoute('mounts')" custom v-slot="{href, navigate}"><a :href="href" class="exception mounts ui-focus-ring" @click.stop="emit('navigate', $event); navigate($event)" data-exception="mounts" :aria-label="`Mounts: ${exceptions.mounts.map(mountLabel).join('; ')}`"><Icon name="folder" size="small" /><span v-for="mount in exceptions.mounts" :key="mount.kind" class="mount-letter" :data-level="mount.level" :title="mountLabel(mount)">{{ mount.letter }}</span></a></router-link>
            <router-link v-if="!displayOnly && (!kind || kind === 'egress' || kind === 'network') && exceptions.egress.length" :to="sectionRoute('exceptions')" custom v-slot="{href, navigate}"><a :href="href" class="exception egress ui-focus-ring" @click.stop="emit('navigate', $event); navigate($event)" data-exception="egress" :title="`Extra egress entries: ${exceptions.egress.join(', ')}`" :aria-label="`${exceptions.egress.length} extra egress entries: ${exceptions.egress.join(', ')}`"><Icon name="shield" size="small" />+{{ exceptions.egress.length }}</a></router-link>
    <span v-if="displayOnly && (kind === 'loose' || kind === 'network') && exceptions.loose" class="exception loose" :title="`Network loose, ${looseLabel(exceptions)}`"><Icon name="globe" size="small" />{{ exceptions.loose_seconds_left === null ? '∞' : compactLeft(exceptions.loose_seconds_left) }}</span>
    <span v-if="displayOnly && kind === 'network' && exceptions.egress.length" class="exception egress" :title="`Extra egress entries: ${exceptions.egress.join(', ')}`"><Icon name="shield" size="small" />+{{ exceptions.egress.length }}</span>
    <span v-if="kind === 'mounts' && exceptions.mounts.length && (displayOnly || !exceptions.mounts.some(m => m.attached))" class="exception mounts">
        <Icon name="folder" size="small" /><span v-for="mount in exceptions.mounts" :key="mount.kind" class="mount-letter" :data-level="mount.level" :title="mountLabel(mount)">{{ mount.letter }}</span>
    </span>
    <template v-else-if="kind === 'mounts' && !exceptions.mounts.length || kind === 'network' && !exceptions.loose && !exceptions.egress.length || kind === 'loose' && !exceptions.loose">{{ fallback }}</template>
</template>
<style scoped>
.exception { display: inline-flex; align-items: center; gap: var(--md-space-4); border-radius: var(--md-shape-extra-small); color: inherit; text-decoration: none; }
.loose { background: var(--md-indicator-surface); color: var(--md-indicator-network); }
.mount-letter { font-weight: var(--md-type-emphasis-weight); }
.mount-letter[data-level="off"] { font-weight: normal; color: var(--md-outline); }
.mount-letter[data-level="short"] { color: var(--md-mount-short); }
.mount-letter[data-level="hour"] { color: var(--md-mount-hour); }
.mount-letter[data-level="hours"] { color: var(--md-mount-hours); }
.mount-letter[data-level="long"] { color: var(--md-mount-long); }
.mount-letter[data-level="unbounded"] { color: var(--md-mount-unbounded); }
/* E-ink has no greys or hues: an off letter is struck through instead of dimmed, and the
   time left is the underline (dotted under 15 min, dashed under 1 h, solid under 4 h,
   none longer, double with no expiry). */
@scope ([data-theme="eink"]) to ([data-theme]) {
    .mount-letter[data-level="off"] { color: inherit; text-decoration: line-through; }
    .mount-letter[data-level="short"] { text-decoration: underline dotted; }
    .mount-letter[data-level="hour"] { text-decoration: underline dashed; }
    .mount-letter[data-level="hours"] { text-decoration: underline solid; }
    .mount-letter[data-level="unbounded"] { text-decoration: underline double; }
}
@scope ([data-profile="eink"]) to ([data-profile]) {
    .mount-letter[data-level="off"] { color: inherit; text-decoration: line-through; }
    .mount-letter[data-level="short"] { text-decoration: underline dotted; }
    .mount-letter[data-level="hour"] { text-decoration: underline dashed; }
    .mount-letter[data-level="hours"] { text-decoration: underline solid; }
    .mount-letter[data-level="unbounded"] { text-decoration: underline double; }
}
</style>
