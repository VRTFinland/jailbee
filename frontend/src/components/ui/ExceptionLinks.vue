<script setup lang="ts">
import type {CardExceptions} from '../../protocol'
import Icon from './Icon.vue'
import MountLetter from './MountLetter.vue'
import {looseLabel, looseTime, mountLabel} from './exceptions'
const props = defineProps<{exceptions: CardExceptions; name: string; kind?: 'loose' | 'mounts' | 'egress' | 'network'; section?: string; fallback?: string; displayOnly?: boolean}>()
const emit = defineEmits<{navigate: [event: MouseEvent]}>()
function sectionRoute(section: string) { return {name: 'container', params: {name: props.name}, query: {section: props.section ?? section}} }
</script>
<template>
    <router-link v-if="!displayOnly && (!kind || kind === 'loose' || kind === 'network') && exceptions.loose" :to="sectionRoute('attention')" custom v-slot="{href, navigate}"><a :href="href" class="exception loose ui-focus-ring" @click.stop="emit('navigate', $event); navigate($event)" data-exception="loose" :title="`Network loose, ${looseLabel(exceptions)}`" :aria-label="`Network loose, ${looseLabel(exceptions)}`"><Icon name="globe" size="small" />{{ looseTime(exceptions) }}</a></router-link>
    <router-link v-if="!displayOnly && (!kind || kind === 'mounts') && exceptions.mounts.some(m => m.attached)" :to="sectionRoute('mounts')" custom v-slot="{href, navigate}"><a :href="href" class="exception mounts ui-focus-ring" @click.stop="emit('navigate', $event); navigate($event)" data-exception="mounts" :aria-label="`Mounts: ${exceptions.mounts.map(mount => mountLabel(mount, exceptions)).join('; ')}`"><Icon name="folder" size="small" /><MountLetter v-for="mount in exceptions.mounts" :key="mount.kind" :mount="mount" :known="exceptions.mounts_known" :title="mountLabel(mount, exceptions)" /></a></router-link>
    <router-link v-if="!displayOnly && (!kind || kind === 'egress' || kind === 'network') && exceptions.egress.length" :to="sectionRoute('exceptions')" custom v-slot="{href, navigate}"><a :href="href" class="exception egress ui-focus-ring" @click.stop="emit('navigate', $event); navigate($event)" data-exception="egress" :title="`Extra egress entries: ${exceptions.egress.join(', ')}`" :aria-label="`${exceptions.egress.length} extra egress entries: ${exceptions.egress.join(', ')}`"><Icon name="shield" size="small" />+{{ exceptions.egress.length }}</a></router-link>
    <span v-if="displayOnly && (kind === 'loose' || kind === 'network') && exceptions.loose" class="exception loose" :title="`Network loose, ${looseLabel(exceptions)}`"><Icon name="globe" size="small" />{{ looseTime(exceptions) }}</span>
    <span v-if="displayOnly && kind === 'network' && exceptions.egress.length" class="exception egress" :title="`Extra egress entries: ${exceptions.egress.join(', ')}`"><Icon name="shield" size="small" />+{{ exceptions.egress.length }}</span>
    <span v-if="kind === 'mounts' && exceptions.mounts.length && (displayOnly || !exceptions.mounts.some(m => m.attached))" class="exception mounts">
        <Icon name="folder" size="small" /><MountLetter v-for="mount in exceptions.mounts" :key="mount.kind" :mount="mount" :known="exceptions.mounts_known" :title="mountLabel(mount, exceptions)" />
    </span>
    <template v-else-if="kind === 'mounts' && !exceptions.mounts.length || kind === 'network' && !exceptions.loose && !exceptions.egress.length || kind === 'loose' && !exceptions.loose">{{ fallback }}</template>
</template>
<style src="./state-layer.css"></style>
<style scoped>
.exception { display: inline-flex; align-items: center; gap: var(--md-space-4); border-radius: var(--md-shape-extra-small); color: inherit; text-decoration: none; }
.loose { background: var(--md-indicator-surface); color: var(--md-indicator-network); }
</style>
