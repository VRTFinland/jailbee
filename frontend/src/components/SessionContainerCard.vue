<script setup lang="ts">
import {computed, nextTick, onBeforeUnmount, onMounted, ref, watch} from "vue"
import {containerActions, presentContextActions} from "../composables/contextActions"
import {useDashboard} from "../dashboard"
import {settings} from "../settings"
import {readItem, writeItem} from "../storage"
import ContainerCard from "./ui/ContainerCard.vue"
import ContainerActions from "./ContainerActions.vue"
import IconButton from "./ui/IconButton.vue"
import StatusChip from "./ui/StatusChip.vue"
import {containerStatus} from "./ui/status"

const props = defineProps<{container: string | null; preview?: 'expanded' | 'minimized'}>()
const dashboard = useDashboard()
const repo = computed(() => (props.preview || dashboard?.state.connected) ?
    dashboard?.state.view?.repos.find(entry => entry.containers.some(row => row.name === props.container)) : undefined)
const row = computed(() => repo.value?.containers.find(entry => entry.name === props.container))
const actionsAvailable = computed(() => !!row.value && !!dashboard &&
    presentContextActions(containerActions(dashboard.state.actionMenus[row.value.name] ?? [])).length > 0)
const card = ref<HTMLElement>()
const small = ref(false)
const collapsed = ref(props.preview === 'minimized')
const menuOpen = ref(false)

function key() { return `jailbee.readerCardCollapsed.${small.value ? 'small' : 'large'}` }
function load(matches: boolean) {
    small.value = matches
    const saved = readItem(key())
    collapsed.value = saved === '1' ? true : saved === '0' ? false : matches
}
async function toggle() {
    collapsed.value = !collapsed.value
    if (!props.preview) writeItem(key(), collapsed.value ? '1' : '0')
    await nextTick()
    card.value?.querySelector<HTMLElement>('[data-reader-card-toggle]')?.focus({preventScroll: true})
}
watch([collapsed, () => row.value?.name, actionsAvailable, () => settings.sessionContainerCard], () => { menuOpen.value = false })
const onCompactChange = (event: MediaQueryListEvent) => load(event.matches)
let compact: MediaQueryList | undefined
onMounted(() => {
    if (props.preview) return
    compact = window.matchMedia('(width < 600px)')
    load(compact.matches)
    compact.addEventListener('change', onCompactChange)
})
onBeforeUnmount(() => compact?.removeEventListener('change', onCompactChange))
</script>

<template>
    <aside v-if="(settings.sessionContainerCard || preview) && row" ref="card" class="reader-card"
        :data-minimized="collapsed || undefined" :data-preview="!!preview || undefined" data-session-container-card aria-label="Container">
        <div v-if="collapsed" class="minimized">
            <button type="button" class="restore ui-state-layer ui-focus-ring" data-reader-card-toggle
                :aria-label="`Restore container card: ${row.short_name}, ${containerStatus(row).label}`" @click="toggle">
                <StatusChip v-bind="containerStatus(row)" icon-only />
            </button>
            <ContainerActions v-if="actionsAvailable" :name="row.name" v-model:open="menuOpen" viewport-anchor />
        </div>
        <ul v-else class="reader-rows">
            <ContainerCard :key="row.name" :row="row" :prefix="repo?.prefix" reader :hide-actions="!actionsAvailable" v-model:menu-open="menuOpen">
                <template #controls><IconButton icon="collapse-content" label="Collapse container card" data-reader-card-toggle @click.stop="toggle" /></template>
            </ContainerCard>
        </ul>
    </aside>
</template>

<style src="./ui/state-layer.css"></style>
<style scoped>
.reader-card {
    --card-top: calc(var(--session-readable-top) + var(--md-space-8));
    --card-right: max(var(--md-space-16), env(safe-area-inset-right));
    --card-left: max(var(--md-space-16), env(safe-area-inset-left));
    --card-bottom: calc(var(--reader-controls-bottom) + var(--md-space-8));
    position: fixed;
    top: var(--card-top);
    right: var(--card-right);
    width: var(--md-layout-card-max);
    max-width: calc(100% - var(--card-left) - var(--card-right));
    max-height: calc(100% - var(--card-top) - var(--card-bottom));
    overflow: auto;
    overscroll-behavior: contain;
    scrollbar-width: thin;
    z-index: var(--md-layer-sticky);
    overflow-anchor: none;
}
.reader-card[data-minimized] { width: max-content; }
.reader-card[data-preview] { position: relative; inset: auto; margin-inline-start: auto; }
.reader-rows { list-style: none; margin: 0; padding: 0; }
.minimized {
    display: flex;
    align-items: center;
    border: 1px solid var(--md-hairline);
    border-radius: var(--md-shape-full);
    background: var(--md-surface-container-lowest);
}
.restore {
    display: grid;
    place-items: center;
    flex: none;
    width: var(--md-target-min);
    height: var(--md-target-min);
    padding: 0;
    border: 0;
    border-radius: var(--md-shape-full);
    background: transparent;
    cursor: pointer;
}
</style>
