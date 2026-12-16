<script setup lang="ts">
import {computed, onBeforeUnmount, onMounted, ref} from "vue"
import {useDashboard} from "../dashboard"
import {settings} from "../settings"
import ContainerCard from "./ui/ContainerCard.vue"
import ContainerActions from "./ContainerActions.vue"
import IconButton from "./ui/IconButton.vue"
import StatusChip from "./ui/StatusChip.vue"
import {containerStatus} from "./ui/status"

const props = defineProps<{container: string | null}>()
const dashboard = useDashboard()
const repo = computed(() => dashboard?.state.view?.repos.find(entry => entry.containers.some(row => row.name === props.container)))
const row = computed(() => repo.value?.containers.find(entry => entry.name === props.container))
const small = ref(false)
const collapsed = ref(false)
const menuOpen = ref(false)
function key() { return `jailbee.readerCardCollapsed.${small.value ? 'small' : 'large'}` }
function load() {
    small.value = window.innerWidth < 600
    try { const saved = localStorage.getItem(key()); collapsed.value = saved === null ? small.value : saved === '1' }
    catch { collapsed.value = small.value }
}
function toggle() {
    collapsed.value = !collapsed.value
    try { localStorage.setItem(key(), collapsed.value ? '1' : '0') } catch { /* Storage is optional. */ }
}
function resize() {
    if ((window.innerWidth < 600) !== small.value) load()
}
onMounted(() => { load(); window.addEventListener('resize', resize) })
onBeforeUnmount(() => window.removeEventListener('resize', resize))
</script>

<template>
    <aside v-if="settings.sessionContainerCard && row" class="reader-card" data-session-container-card aria-label="Container">
        <div v-if="collapsed" class="minimized">
            <button type="button" class="restore ui-focus-ring" :aria-label="`Restore container card: ${row.short_name}, ${containerStatus(row).label}`" @click="toggle"><StatusChip v-bind="containerStatus(row)" icon-only /></button>
            <ContainerActions :name="row.name" v-model:open="menuOpen" />
        </div>
        <ul v-else class="reader-rows"><ContainerCard :row="row" :prefix="repo?.prefix" reader>
            <template #controls><IconButton icon="collapse-content" label="Collapse container card" @click.stop="toggle" /></template>
        </ContainerCard></ul>
    </aside>
</template>

<style scoped>
.reader-card { position: fixed; top: calc(var(--session-readable-top) + var(--md-space-16)); right: var(--md-space-16); width: min(26rem, calc(100vw - var(--md-space-32))); max-height: calc(100dvh - var(--session-readable-top) - var(--composer-height) - var(--md-space-32)); overflow: auto; z-index: var(--md-layer-sticky); overflow-anchor: none; }
.reader-rows { list-style: none; margin: 0; padding: 0; }
.minimized { display: flex; justify-content: flex-end; align-items: center; }
.restore { display: flex; align-items: center; justify-content: center; min-width: var(--md-target-min); min-height: var(--md-target-min); border: 1px solid var(--md-hairline); border-radius: var(--md-shape-full); background: var(--md-surface-container-lowest); cursor: pointer; }
</style>
