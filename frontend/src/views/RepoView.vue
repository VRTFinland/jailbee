<script setup lang="ts">
import TitleBar from "../components/TitleBar.vue"
import ContainerFilter from "../components/ContainerFilter.vue"
import {computed, ref} from "vue"
import {useRoute} from "vue-router"
import PageNav from "../components/PageNav.vue"
import RepoList from "../components/RepoList.vue"
import HostBar from "../components/ui/HostBar.vue"
import {useDashboard} from "../dashboard"
import {usePager} from "../composables/usePager"

// The front page scoped to one repository: the same cards, header, host bar and
// menus (including the repository actions menu in the heading), no session list.
const readableTop = ref(0)
const pager = usePager(() => readableTop.value)
const route = useRoute()
const prefix = computed(() => String(route.params.prefix))
const dashboard = useDashboard()
const full = computed(() => dashboard?.state.view ?? null)
const view = computed(() => full.value
    ? {...full.value, repos: full.value.repos.filter(repo => repo.prefix === prefix.value)} : null)
const listedContainers = computed(() => full.value?.repos.flatMap(
    repo => repo.containers.map(row => row.name),
) ?? [])
const connected = computed(() => dashboard?.state.connected ?? false)
</script>

<template>
    <div>
        <TitleBar @readable-top="readableTop = $event" :title="prefix" :crumbs="[{label: 'JailBee', to: {name: 'front'}}]" context="containers"><ContainerFilter /></TitleBar>
        <div class="page">
            <p v-if="!connected" class="notice">Connecting…</p>
            <main>
                <p v-if="view === null" class="muted">Waiting for the first update…</p>
                <p v-else-if="view.repos.length === 0" class="notice ui-notice">Repository not found.</p>
                <template v-else>
                    <HostBar v-if="view.host" :host="view.host" />
                    <RepoList :key="prefix" :view="view" :show-filter-notice="false" :listed-containers="listedContainers" />
                </template>
            </main>
            <PageNav :pager="pager" />
        </div>
    </div>
</template>

<style scoped>
/* Same page frame as the front page: no content cap, 28px gutter from tablet up. */
.page {
    margin: 0 auto;
    padding: var(--md-space-16);
}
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
