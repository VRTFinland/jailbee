<script setup lang="ts">
import {computed, onBeforeUnmount, onMounted, ref, watch} from "vue"
import {useRoute, useRouter} from "vue-router"
import TitleBar from "../components/TitleBar.vue"
import ContainerFileReader from "../components/ContainerFileReader.vue"
import {fileMode, isHtml, type FileEntry, type FileMode} from "../fileTypes"
import PageNav from "../components/PageNav.vue"
import {usePager} from "../composables/usePager"
import FileDrawer from "../components/FileDrawer.vue"
import FilePathHeader from "../components/ui/FilePathHeader.vue"
import IconButton from "../components/ui/IconButton.vue"
import {useFileStepping} from "../composables/useFileStepping"

const header = ref<HTMLElement | null>(null)
const pager = usePager(() => header.value?.getBoundingClientRect().bottom ?? 0)
const route = useRoute()
const router = useRouter()
const name = computed(() => String(route.params.name))
const path = computed(() => {
    const parts = Array.isArray(route.params.path) ? route.params.path : []
    return route.query.home === "1" && parts[0] === "~" ? `~/${parts.slice(1).join("/")}` : `/${parts.join("/")}`
})
const entry = ref<FileEntry | null>()
const reader = ref<InstanceType<typeof ContainerFileReader> | null>(null)
const mode = computed(() => fileMode(route.query.file ? route.query.pageMode : route.query.mode))
const line = computed(() => {
    const value = route.query.file ? route.query.pageLine : route.query.line
    return typeof value === "string" ? value : ""
})
function setMode(mode: FileMode) {
    void router.replace({query: {...route.query, [route.query.file ? "pageMode" : "mode"]: mode}, hash: route.hash})
}
const hidden = ref(false)
function target(path: string) {
    return {name: "container-files", params: {name: name.value, path: path.split("/").filter(Boolean)}, query: path.startsWith("~/") ? {home: "1"} : {}}
}
const {headerPath, siblings, index, truncated, status, step, onKeydown, refresh: refreshSiblings} = useFileStepping(
    path, name, hidden, entry,
    next => { const {line: _line, mode: _mode, ...query} = route.query; void router.replace({...target(next), query, hash: route.hash}) },
    () => !route.query.file,
)
const steppingControls = ref<HTMLElement | null>(null)
watch([index, siblings], ([position, files]) => {
    const active = document.activeElement as HTMLElement | null
    if (!steppingControls.value?.contains(active)) return
    if ((active?.getAttribute("aria-label") === "Next file" && position === files.length - 1 && position >= 0) ||
        (active?.getAttribute("aria-label") === "Previous file" && position === 0)) steppingControls.value.focus()
}, {flush: "sync"})
onMounted(() => window.addEventListener("keydown", onKeydown))
onBeforeUnmount(() => window.removeEventListener("keydown", onKeydown))
const crumbs = computed(() => {
    const parts = path.value.split("/").filter(Boolean)
    return [
        {label: "JailBee", to: {name: "front"}},
        {label: name.value, to: {name: "container", params: {name: name.value}}},
        {label: "/", to: target("/")},
        ...parts.slice(0, -1).map((label, index) => ({label, to: target("/" + parts.slice(0, index + 1).join("/"))})),
    ]
})
const ancestorHref = (path: string) => router.resolve(target(path)).href
function navigate(next: string, line?: string, mode?: FileMode) {
    const directory = next === "/" || next === path.value || path.value.startsWith(next + "/") ||
        (entry.value?.kind === "directory" && (next === entry.value.path || entry.value.path.startsWith(next + "/") ||
            entry.value.entries.some(item => item.name === next.slice(next.lastIndexOf("/") + 1) && item.type === "directory")))
    if (directory) void router.push(target(next))
    else {
        const {line: _line, mode: _mode, ...query} = route.query
        if (!route.query.file) {
            if (_mode !== undefined) query.pageMode = _mode
            if (_line !== undefined) query.pageLine = _line
        }
        void router.push({query: {...query, file: next, ...(line ? {line} : {}), ...(mode ? {mode} : {})}})
    }
}
</script>

<template>
    <div>
        <div ref="header" class="file-page-header">
            <TitleBar :container="name" :title="path.split('/').filter(Boolean).at(-1) || '/'" :crumbs="crumbs" />
            <div class="page file-page-controls">
                <FilePathHeader :path="headerPath" :href="ancestorHref" @navigate="router.push(target($event))" />
                <div ref="steppingControls" class="file-stepping" tabindex="-1">
                    <template v-if="entry?.kind !== 'directory'">
                        <IconButton icon="back" label="Previous file" :disabled="index <= 0" @click="step(-1)" />
                        <span role="status" aria-live="polite"><template v-if="index >= 0">{{ index + 1 }} / {{ siblings.length }}<template v-if="truncated"> (partial)</template></template><template v-else>{{ status }}</template></span>
                        <IconButton icon="forward" label="Next file" :disabled="index < 0 || index === siblings.length - 1" @click="step(1)" />
                    </template>
                    <template v-if="isHtml(path)">
                        <IconButton icon="article" label="Preview" :aria-pressed="mode === 'preview'" @click="setMode('preview')" />
                        <IconButton icon="code" label="Source" :aria-pressed="mode !== 'preview'" @click="setMode('source')" />
                    </template>
                    <template v-else-if="entry?.kind === 'markdown'">
                        <IconButton icon="article" label="Rendered" :aria-pressed="!reader?.source" @click="reader && (reader.source = false)" />
                        <IconButton icon="code" label="Source" :aria-pressed="!!reader?.source" @click="reader && (reader.source = true)" />
                    </template>
                    <IconButton icon="refresh" label="Refresh file" @click="refreshSiblings(); reader?.refresh()" />
                    <IconButton v-if="entry && entry.kind !== 'directory'" icon="download" label="Download file" @click="reader?.download()" />
                </div>
            </div>
        </div>
        <main class="page">
            <ContainerFileReader ref="reader" :container="name" :path="path" :line="line" :mode="mode" :controls="false" :hidden="hidden" @hidden-change="hidden = $event" @swipe="step" @entry="entry = $event" @navigate="navigate" />
        </main>
        <PageNav :pager="pager" />
        <FileDrawer :container="name" :hidden="hidden" />
    </div>
</template>

<style scoped>
.file-page-header { position: sticky; top: var(--app-banner-height, 0); z-index: var(--md-layer-sticky); background: var(--md-surface); }
.file-stepping { display: flex; align-items: center; flex-wrap: wrap; gap: var(--md-space-4); }
.page { margin: 0 auto; padding: var(--md-space-16); }
.file-page-controls { padding-block: 0; }
</style>
