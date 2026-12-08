<script setup lang="ts">
import {computed, nextTick, onBeforeUnmount, onMounted, ref, watch} from 'vue'
import {useRouter} from 'vue-router'
import type {ContainerCardData} from '../../protocol'
import Menu, {type MenuItem} from './Menu.vue'
import SessionPill from './SessionPill.vue'
import {fitPills, sessionLabel, sessionsTooltip} from './pillFit'

const props = defineProps<{sessions: ContainerCardData['sessions']; prefix?: string; name: string; compact?: boolean; dense?: boolean; shown?: number | null}>()
const emit = defineEmits<{navigate: []}>()
const router = useRouter()
const root = ref<HTMLElement | null>(null)
const measured = ref<number | null>(null)
const shown = computed(() => props.dense ? measured.value : props.shown ?? null)
const folded = computed(() => shown.value === null ? 0 : Math.max(0, props.sessions.length - shown.value))
const tooltip = computed(() => sessionsTooltip(props.sessions))
function route(session: ContainerCardData['sessions'][number]) {
    return props.prefix && session.session_id ? {name: 'session', params: {prefix: props.prefix, agent: session.agent, sessionId: session.session_id}} : null
}
const items = computed<MenuItem[]>(() => props.sessions.flatMap((session, index) => shown.value !== null && index >= shown.value ? [{value: String(index), label: sessionLabel(session), ...(route(session) ? {} : {disabled: true})}] : []))
function open(value: string) {
    const session = props.sessions[Number(value)]
    const target = session && route(session)
    if (target) { void router.push(target); emit('navigate') }
}
function measure() {
    const el = root.value
    if (!props.dense || !el || !el.clientWidth) return
    const widths = [...el.querySelectorAll<HTMLElement>('.session-pill')].map(pill => pill.offsetWidth)
    measured.value = fitPills({widths, gap: parseFloat(getComputedStyle(el).columnGap) || 0, chip: el.querySelector<HTMLElement>('[data-pill-more]')?.offsetWidth ?? 0, budget: el.clientWidth, narrow: false})
}
let observer: ResizeObserver | undefined
onMounted(() => { measure(); if (props.dense && root.value && typeof ResizeObserver !== 'undefined') { observer = new ResizeObserver(measure); observer.observe(root.value) } })
onBeforeUnmount(() => observer?.disconnect())
watch(() => props.sessions, () => nextTick(measure), {flush: 'post'})
</script>

<template>
    <span ref="root" class="session-strip" :class="{dense}">
        <template v-for="(session, index) in sessions" :key="session.session_id ?? index">
            <router-link v-if="route(session)" :to="route(session)!" class="pill-link ui-focus-ring" @click.stop="emit('navigate')" :data-folded="shown !== null && index >= shown || undefined" :aria-hidden="shown !== null && index >= shown || undefined" :tabindex="shown !== null && index >= shown ? -1 : undefined"><SessionPill :state="session.state" :age="session.activity_age_seconds" :recent-idle="session.recent_idle" :agent="session.agent" :cache="session.cache_state" :cache-age="session.cache_age_seconds" :dense="dense" /></router-link>
            <SessionPill v-else :state="session.state" :age="session.activity_age_seconds" :recent-idle="session.recent_idle" :agent="session.agent" :cache="session.cache_state" :cache-age="session.cache_age_seconds" :dense="dense" :data-folded="shown !== null && index >= shown || undefined" :aria-hidden="shown !== null && index >= shown || undefined" />
        </template>
        <Menu v-if="!compact && sessions.length > 1" class="pill-more-menu" :data-folded="!folded || undefined" :label="`More sessions in ${name}`" :items="items" @select="open"><template #trigger><button type="button" class="pill-more ui-pill ui-focus-ring" data-pill-more :data-folded="!folded || undefined" :tabindex="folded ? undefined : -1" :aria-hidden="folded ? undefined : true" :title="tooltip" :aria-label="`${folded} more sessions: ${tooltip.replaceAll('\n', '; ')}`" @click.stop>+{{ folded || sessions.length - 1 }}</button></template></Menu>
    </span>
</template>
<style src="./pill.css"></style>
<style scoped>
.session-strip { position: relative; display: inline-flex; align-items: center; gap: var(--md-space-4); min-width: 0; }
.session-strip.dense { width: 100%; }
.session-strip :deep([data-folded]) { position: absolute; visibility: hidden; pointer-events: none; }
.pill-link, .pill-more-menu { display: inline-flex; flex: none; border-radius: var(--md-shape-full); color: inherit; text-decoration: none; }
.pill-more { cursor: pointer; }
</style>
