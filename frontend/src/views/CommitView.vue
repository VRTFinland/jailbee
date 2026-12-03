<script setup lang="ts">
import {computed, ref, watch} from "vue"
import {useRoute} from "vue-router"
import {apiFetch} from "../api"
import TitleBar from "../components/TitleBar.vue"
import FileDrawer from "../components/FileDrawer.vue"

interface FileChange { path: string; status: string; added: number | null; removed: number | null; binary: boolean; diff_html: string }
interface Commit { sha: string; subject: string; message: string; author: string; time: string; files: FileChange[]; repo: string; range?: string; commits?: {sha: string; subject: string; author: string; time: string}[] }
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
function fileHref(repo: string, path: string): string {
    return `/#/containers/${encodeURIComponent(name.value)}/files?${new URLSearchParams({file: `${repo}/${path}`})}`
}
const crumbs = computed(() => [
    {label: "JailBee", to: {name: "front"}},
    {label: name.value, to: {name: "container", params: {name: name.value}}},
])
</script>

<template>
    <div>
        <TitleBar :title="commit?.subject || rev" :crumbs="crumbs" />
        <main class="page">
            <p v-if="error" role="alert">{{ error }}</p>
            <p v-else-if="!commit">Loading commit…</p>
            <article v-else>
                <h1>{{ commit.range || commit.subject }}</h1>
                <section v-if="commit.range" aria-label="Commits in range">
                    <h2>Commits</h2>
                    <ul>
                        <li v-for="entry in commit.commits" :key="entry.sha">
                            <a :href="`/#/containers/${encodeURIComponent(name)}/commits/${entry.sha}`"><code>{{ entry.sha.slice(0, 7) }}</code> {{ entry.subject }}</a>
                            {{ entry.author }} · {{ entry.time }}
                        </li>
                    </ul>
                    <h2>Combined diff</h2>
                </section>
                <p>{{ commit.author }} · {{ commit.time }} · <code>{{ commit.sha }}</code></p>
                <pre class="message">{{ commit.message }}</pre>
                <h2>Changed files</h2>
                <ul>
                    <li v-for="file in commit.files" :key="file.path">
                        <a :href="fileHref(commit.repo, file.path)">{{ file.path }}</a>
                        {{ file.status }} <span v-if="file.binary">Binary</span><span v-else>+{{ file.added }} −{{ file.removed }}</span>
                    </li>
                </ul>
                <section v-for="file in commit.files" :key="file.path">
                    <h2>{{ file.path }}</h2>
                    <p v-if="file.binary">Binary file</p>
                    <div v-else class="diff" v-html="file.diff_html" />
                </section>
            </article>
        </main>
        <FileDrawer :container="name" />
    </div>
</template>

<style scoped>
.page { max-width: var(--md-layout-content-max); margin: 0 auto; padding: var(--md-space-16); }
.message { white-space: pre-wrap; overflow-wrap: anywhere; }
.diff { overflow-x: auto; }
section { margin-top: var(--md-space-24); }
</style>
