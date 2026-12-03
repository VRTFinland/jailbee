<script setup lang="ts">
import {onScopeDispose, reactive, useId, watch} from "vue"
import Button from "./ui/Button.vue"

export interface FileChange {
    path: string; old_path?: string; status: string; added: number | null; removed: number | null
    binary: boolean; deferred?: boolean; diff_html: string
}
export interface Commit {
    sha: string; subject: string; message: string; author: string; time: string
    files: FileChange[]; repo: string; range?: string | null
    commits?: {sha: string; subject: string; author: string; time: string}[]
}
const props = defineProps<{commit: Commit; container: string; fetchDiff?: (file: FileChange) => Promise<FileChange>}>()
const id = useId()
const states = reactive<Record<string, {open: boolean; loading: boolean; html: string | null; error: string}>>({})
let generation = 0
watch(() => props.commit, () => {
    generation++
    for (const key of Object.keys(states)) delete states[key]
})
onScopeDispose(() => { generation++ })
function state(file: FileChange) {
    return states[file.path] ??= {open: !file.deferred, loading: false, html: null, error: ""}
}
async function toggle(file: FileChange) {
    const entry = state(file)
    if (entry.loading) return
    if (!entry.open && file.deferred && entry.html === null) {
        if (!props.fetchDiff) return
        const current = generation
        entry.loading = true
        entry.error = ""
        try {
            const result = await props.fetchDiff(file)
            if (current !== generation) return
            entry.html = result.diff_html
            entry.open = true
        } catch {
            if (current === generation) entry.error = "Diff unavailable or exceeds the download limit."
        } finally {
            if (current === generation) entry.loading = false
        }
    } else entry.open = !entry.open
}
function commitHref(sha: string): string {
    return `/#/containers/${encodeURIComponent(props.container)}/commits/${encodeURIComponent(sha)}?${new URLSearchParams({directory: props.commit.repo})}`
}
function fileHref(file: FileChange): string {
    return `/#/containers/${encodeURIComponent(props.container)}/files?${new URLSearchParams({file: `${props.commit.repo}/${file.path}`})}`
}
</script>

<template>
    <article class="commit-review">
        <h1>{{ commit.range || commit.subject }}</h1>
        <section v-if="commit.range" aria-label="Commits in range">
            <h2>Commits</h2>
            <ul class="commit-list">
                <li v-for="entry in commit.commits" :key="entry.sha">
                    <a :href="commitHref(entry.sha)"><code>{{ entry.sha.slice(0, 7) }}</code> {{ entry.subject }}</a>
                    <p class="metadata">{{ entry.author }} · <time>{{ entry.time }}</time></p>
                </li>
            </ul>
            <h2>Combined diff</h2>
        </section>
        <template v-else>
            <p class="metadata">{{ commit.author }} · <time>{{ commit.time }}</time> · <code>{{ commit.sha }}</code></p>
            <pre class="message">{{ commit.message }}</pre>
        </template>
        <h2>Changed files</h2>
        <ul class="file-list">
            <li v-for="file in commit.files" :key="file.path">
                <a v-if="file.status !== 'D'" :href="fileHref(file)">{{ file.path }}</a><span v-else>{{ file.path }}</span>
                <span class="stats">{{ file.status }} <span v-if="file.binary">Binary</span><span v-else>+{{ file.added }} -{{ file.removed }}</span></span>
            </li>
        </ul>
        <section v-for="(file, index) in commit.files" :key="file.path" class="file-diff" :aria-label="file.path">
            <h2><a v-if="file.status !== 'D'" :href="fileHref(file)">{{ file.path }}</a><span v-else>{{ file.path }}</span></h2>
            <p v-if="file.old_path && file.old_path !== file.path" class="metadata">Renamed from {{ file.old_path }}</p>
            <p v-if="file.binary">Binary file</p>
            <template v-else>
                <Button :aria-expanded="state(file).open" :aria-controls="`${id}-diff-${index}`" :disabled="state(file).loading" @click="toggle(file)">
                    {{ state(file).loading ? 'Loading diff...' : state(file).open ? 'Hide diff' : 'Show diff' }}
                </Button>
                <p v-if="file.deferred && !state(file).open" class="metadata">Large diff; load on demand.</p>
                <p v-if="state(file).error" role="alert">{{ state(file).error }}</p>
                <div v-if="state(file).open" :id="`${id}-diff-${index}`" class="diff" tabindex="0" :aria-label="`Diff for ${file.path}`" v-html="state(file).html ?? file.diff_html" />
            </template>
        </section>
    </article>
</template>

<style scoped>
.commit-review { min-width: 0; overflow-wrap: anywhere; color: var(--md-on-surface); }
h1 { margin: 0 0 var(--md-space-16); font-size: var(--md-type-title-large-size); line-height: var(--md-type-title-large-line-height); }
h2 { margin: 0 0 var(--md-space-8); font-size: var(--md-type-title-medium-size); line-height: var(--md-type-title-medium-line-height); }
p { margin-block: var(--md-space-8); }
.metadata { color: var(--md-on-surface-variant); font-size: var(--md-type-body-small-size); line-height: var(--md-type-body-small-line-height); }
.message { margin-block: var(--md-space-16); white-space: pre-wrap; overflow-wrap: anywhere; font-size: var(--font-size-code); }
.file-list, .commit-list { margin-block: var(--md-space-16); padding-inline-start: var(--md-space-24); }
.file-list li { margin-block: var(--md-space-8); }
.stats { display: inline-block; margin-inline-start: var(--md-space-8); white-space: nowrap; font-family: var(--md-font-mono); }
.file-diff { margin-block-start: var(--md-space-24); padding-block-start: var(--md-space-16); border-top: 1px solid var(--md-outline-variant); }
.diff { max-width: 100%; overflow-x: auto; margin-block-start: var(--md-space-8); background: var(--md-surface-container-low); font-size: var(--font-size-code); }
.diff :deep(pre) { margin: 0; padding: var(--md-space-12); }
.diff :deep(.gi) { color: var(--md-indicator-git-ahead); }
.diff :deep(.gd) { color: var(--md-indicator-git-behind); }
.diff :deep(.gh), .diff :deep(.gu) { font-weight: var(--md-type-emphasis-weight); }
</style>
