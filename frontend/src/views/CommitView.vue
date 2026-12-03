<script setup lang="ts">
import {computed, ref, watch} from "vue"
import {useRoute} from "vue-router"
import {apiFetch} from "../api"
import TitleBar from "../components/TitleBar.vue"
import FileDrawer from "../components/FileDrawer.vue"
import CommitReview, {type Commit, type FileChange} from "../components/CommitReview.vue"

const route = useRoute()
const name = computed(() => String(route.params.name))
const rev = computed(() => String(route.params.rev))
const commit = ref<Commit | null>(null)
const error = ref("")
watch([name, rev], async ([container, revision], _old, onCleanup) => {
    let active = true
    onCleanup(() => { active = false })
    commit.value = null
    error.value = ""
    try {
        const result = await apiFetch<Commit>(`/api/containers/${encodeURIComponent(container)}/commits?${new URLSearchParams({rev: revision})}`)
        if (active) commit.value = result
    } catch {
        if (active) error.value = "Commit not found or unavailable."
    }
}, {immediate: true})
async function fetchDiff(file: FileChange): Promise<FileChange> {
    const revision = commit.value?.range || commit.value?.sha || rev.value
    const result = await apiFetch<Commit>(`/api/containers/${encodeURIComponent(name.value)}/commits?${new URLSearchParams({rev: revision, file: file.path})}`)
    const found = result.files.find(entry => entry.path === file.path)
    if (!found || found.deferred || found.binary) throw new Error("Diff unavailable")
    return found
}
const crumbs = computed(() => [
    {label: "JailBee", to: {name: "front"}},
    {label: name.value, to: {name: "container", params: {name: name.value}}},
])
</script>

<template>
    <div>
        <TitleBar :title="commit?.range || commit?.subject || rev" :crumbs="crumbs" />
        <main class="page">
            <p v-if="error" role="alert">{{ error }}</p>
            <p v-else-if="!commit">Loading commit…</p>
            <CommitReview v-else :key="`${name}:${rev}`" :commit="commit" :container="name" :fetch-diff="fetchDiff" />
        </main>
        <FileDrawer :container="name" />
    </div>
</template>

<style scoped>
.page { max-width: var(--md-layout-content-max); margin: 0 auto; padding: var(--md-space-16); }
</style>
