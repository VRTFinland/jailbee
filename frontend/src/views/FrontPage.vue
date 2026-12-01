<script setup lang="ts">
import TitleBar from "../components/TitleBar.vue"
import ContainerFilter from "../components/ContainerFilter.vue"
import IconButton from "../components/ui/IconButton.vue"
import {computed, ref} from "vue"
import RepoList from "../components/RepoList.vue"
import HostBar from "../components/ui/HostBar.vue"
import PageNav from "../components/PageNav.vue"
import {usePager} from "../composables/usePager"
import {useSlowView} from "../composables/useSlowView"
import {useDashboard} from "../dashboard"
import {settings} from "../settings"

const props = withDefaults(defineProps<{refreshMs?: number}>(), {refreshMs: 60_000})

const dashboard = useDashboard()
const readableTop = ref(0)
const pager = usePager(() => readableTop.value)
const eink = computed(() => settings.displayProfile === "eink")
// E-ink: the list is a displayed copy refreshed slowly or on demand.
const {shown: view, refresh} = useSlowView(
    () => dashboard?.state.view ?? null,
    () => eink.value,
    () => props.refreshMs,
)
const status = computed(() => dashboard?.state.status ?? null)
const connected = computed(() => dashboard?.state.connected ?? false)
</script>

<template>
    <div>
        <TitleBar @readable-top="readableTop = $event" title="JailBee" context="containers"><ContainerFilter /></TitleBar>
        <div class="page">
            <IconButton v-if="eink" class="refresh" icon="refresh" label="Refresh" @click="refresh" />

            <p v-if="!connected" class="notice">Connecting…</p>
            <p v-else-if="status" class="notice">{{ status }}</p>

            <main>
                <p v-if="view === null" class="muted">Waiting for the first update…</p>
                <template v-else>
                    <HostBar v-if="view.host" :host="view.host" />
                    <RepoList :view="view" :show-filter-notice="false" />
                </template>
            </main>
            <PageNav :pager="pager" />
        </div>
    </div>
</template>

<style scoped>
/* No content cap: the card grid fills the width, inside the page gutters. */
.page {
    margin: 0 auto;
    padding: var(--md-space-16);
}
/* Desktop and tablet: a wider page gutter (28px at the 16px root), no family overhang. */
@media (width >= 600px) {
    .page {
        padding-inline: 1.75rem;
    }
}
.notice {
    margin: var(--md-space-16) 0;
    padding: var(--md-space-8) var(--md-space-16);
    background: var(--md-primary-container);
    color: var(--md-on-primary-container);
    border-radius: var(--md-shape-medium);
}
.muted {
    color: var(--md-on-surface-variant);
}
</style>
