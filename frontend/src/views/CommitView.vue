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
const directory = computed(() => typeof route.query.directory === "string" ? route.query.directory : undefined)
const commit = ref<Commit | null>(null)
const error = ref("")
watch([name, rev, directory], async ([container, revision, cwd], _old, onCleanup) => {
    let active = true
    onCleanup(() => { active = false })
    commit.value = null
    error.value = ""
    try {
        const query = new URLSearchParams({rev: revision})
        if (cwd !== undefined) query.set("directory", cwd)
        const result = await apiFetch<Commit>(`/api/containers/${encodeURIComponent(container)}/commits?${query}`)
        if (active) commit.value = result
    } catch (reason) {
        if (active) error.value = reason instanceof Error && reason.message.startsWith("API error 413:")
            ? "Commit or range exceeds the review limits (at most 100 commits per range). Try a smaller range; review an oversized individual commit locally."
            : "Commit not found or unavailable."
    }
}, {immediate: true})
async function fetchDiff(file: FileChange): Promise<FileChange> {
    const revision = commit.value?.range || commit.value?.sha || rev.value
    const query = new URLSearchParams({rev: revision, file: file.path})
    const cwd = commit.value?.repo ?? directory.value
    if (cwd !== undefined) query.set("directory", cwd)
    const result = await apiFetch<Commit>(`/api/containers/${encodeURIComponent(name.value)}/commits?${query}`)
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
        <TitleBar :container="name" :title="commit?.range || commit?.subject || rev" :crumbs="crumbs" />
        <main class="page">
            <p v-if="error" role="alert">{{ error }}</p>
            <p v-else-if="!commit">Loading commit…</p>
            <CommitReview v-else :key="`${name}:${rev}:${directory}`" :commit="commit" :container="name" :fetch-diff="fetchDiff" />
        </main>
        <FileDrawer :container="name" />
    </div>
</template>

<style scoped>
.page { max-width: var(--md-layout-content-max); margin: 0 auto; padding: var(--md-space-16); }
</style>
