<script setup lang="ts">
import {computed, onBeforeUnmount, onMounted, ref, watch} from "vue"
import {useRoute, useRouter} from "vue-router"
import {readItem, writeItem} from "../storage"
import {apiFetch} from "../api"
import {settings} from "../settings"
import Dialog from "./ui/Dialog.vue"
import FilePathHeader from "./ui/FilePathHeader.vue"
import IconButton from "./ui/IconButton.vue"
import Menu from "./ui/Menu.vue"
import ContainerFileReader from "./ContainerFileReader.vue"
import PageNav from "./PageNav.vue"
import {usePager} from "../composables/usePager"
import type {FileEntry} from "../fileTypes"

const props = defineProps<{container: string; line?: string; hidden?: boolean}>()
const route = useRoute()
const router = useRouter()
const path = computed(() => typeof route.query.file === "string" ? route.query.file : "")
const line = computed(() => props.line ?? (typeof route.query.line === "string" ? route.query.line : undefined))
const phone = ref(window.innerWidth < 768)
const preference = readItem("jailbee.fileDrawerSize")
const desktopSize = ref<"normal" | "maximized">(preference === "maximized" ? "maximized" : "normal")
const initialSize = phone.value ? "maximized" : desktopSize.value
const size = ref<"normal" | "maximized" | "minimized">(initialSize)
const restoredSize = ref<"normal" | "maximized">(initialSize)
const dialogSize = computed({
    get: () => size.value,
    set: (value: "normal" | "maximized" | "minimized") => {
        size.value = size.value === "minimized" && value !== "minimized" ? restoredSize.value : value
    },
})
const reader = ref<InstanceType<typeof ContainerFileReader> | null>(null)
const metadata = ref<FileEntry | null>(null)
const drawerHidden = ref<boolean | null>(null)
const hidden = computed(() => drawerHidden.value ?? props.hidden ?? false)
const siblings = ref<string[]>([])
const parentPath = (file: string) => file.slice(0, file.lastIndexOf("/")) || "/"
const resolvedPath = computed(() => metadata.value?.path ?? path.value)
const folder = computed(() => {
    if (!path.value || !metadata.value || metadata.value.kind === "directory") return null
    // Keep an absolute symlink in the listing the user opened it from.
    return parentPath(path.value.startsWith("/") ? path.value : resolvedPath.value)
})
const index = computed(() => siblings.value.indexOf(path.value.startsWith("/") ? path.value : resolvedPath.value))
let cache: {key: string; files: Promise<string[]>} | undefined
watch(path, value => { if (!value) drawerHidden.value = null })
watch([folder, () => props.container, hidden], async ([directory, container, showHidden], _, onCleanup) => {
    if (!directory || !container) {
        if (!path.value || metadata.value?.kind === "directory") cache = undefined
        siblings.value = []
        return
    }
    const key = JSON.stringify([container, directory, showHidden])
    if (cache?.key !== key) {
        siblings.value = []
        const query = new URLSearchParams({path: directory, show_hidden: String(showHidden)})
        const files = apiFetch<FileEntry>(`/api/containers/${encodeURIComponent(container)}/files/entry?${query}`)
            .then(result => result.kind === "directory"
                ? result.entries.filter(item => item.type === "file").map(item => `${directory === "/" ? "" : directory}/${item.name}`)
                : [])
        cache = {key, files}
    }
    const request = cache
    let cancelled = false
    onCleanup(() => { cancelled = true })
    try {
        const files = await request.files
        if (!cancelled) siblings.value = files
    } catch { if (cache === request) cache = undefined }
}, {immediate: true})
function step(delta: number) {
    const next = index.value >= 0 ? siblings.value[index.value + delta] : undefined
    if (!next || size.value === "minimized") return false
    void router.replace(destination(next))
    return true
}
function onKeydown(event: KeyboardEvent) {
    if (event.defaultPrevented || event.isComposing || event.altKey || event.ctrlKey || event.metaKey || event.shiftKey) return
    const target = event.target
    if (target instanceof Element && target.closest('input, textarea, select, [contenteditable]:not([contenteditable="false"]), [role="menu"]')) return
    if (window.getSelection()?.toString()) return
    const delta = event.key === "ArrowLeft" ? -1 : event.key === "ArrowRight" ? 1 : 0
    if (delta && step(delta)) {
        event.preventDefault()
        event.stopPropagation()
    }
}
function resize() {
    const wasPhone = phone.value
    phone.value = window.innerWidth < 768
    if (phone.value !== wasPhone) {
        const expanded = phone.value ? "maximized" : desktopSize.value
        if (size.value === "minimized") restoredSize.value = expanded
        else size.value = expanded
    }
}
// The docked panel ends where the composer begins: Dialog reads the root `--dock-bottom`
// variable, which App.vue keeps current from the measured composer.
onMounted(() => window.addEventListener("resize", resize))
onBeforeUnmount(() => window.removeEventListener("resize", resize))
watch(size, (value, previous) => {
    if (value === "minimized" && previous !== "minimized") restoredSize.value = previous
    else if (value !== "minimized" && !phone.value) {
        desktopSize.value = value
        writeItem("jailbee.fileDrawerSize", value)
    }
})
watch([path, line], () => {
    if (size.value === "minimized") size.value = restoredSize.value
})
const header = ref<HTMLElement | null>(null)
const scroller = () => header.value?.closest<HTMLElement>('[role="dialog"]') ?? null
const paging = computed(() => !!path.value && size.value !== "minimized" && !!scroller()
    && metadata.value?.kind !== "pdf" && metadata.value?.kind !== "image")
const pager = usePager(
    () => header.value?.getBoundingClientRect().height ?? 0,
    () => 0,
    () => settings.pageStep / 100,
    scroller,
    () => paging.value,
)
const open = computed({
    get: () => !!path.value,
    set: (value: boolean) => {
        if (value) return
        const {file: _file, line: _line, ...query} = route.query
        void router.replace({query, hash: route.hash})
    },
})
function destination(file: string, targetLine?: string) {
    const {line: _line, ...query} = route.query
    return {query: {...query, file, ...(targetLine ? {line: targetLine} : {})}, hash: route.hash}
}
function navigate(file: string, targetLine?: string) {
    if (size.value === "minimized") size.value = restoredSize.value
    void router.push(destination(file, targetLine))
}
const menuItems = computed(() => [
    {value: "refresh", label: "Refresh file"},
    ...(metadata.value?.kind !== "directory" ? [{value: "download", label: "Download file", disabled: !metadata.value}] : []),
    {value: "maximize", label: size.value === "maximized" ? "Restore dialog size" : "Maximize dialog"},
])
function action(value: string) {
    if (value === "refresh") void reader.value?.refresh()
    else if (value === "download") void reader.value?.download()
    else if (value === "maximize") size.value = size.value === "maximized" ? "normal" : "maximized"
}
</script>

<template>
    <Dialog v-model:open="open" v-model:size="dialogSize" :title="path" :placement="phone ? 'sheet' : 'drawer'" :docked="!phone" flush preserve-scroll hide-header @keydown="onKeydown">
        <header ref="header" class="file-header">
            <div class="file-heading">
                <FilePathHeader :path="resolvedPath" :href="file => router.resolve(destination(file)).href" @navigate="navigate" />
                <div class="file-window-controls">
                    <IconButton icon="remove" label="Minimize dialog" @click="size = 'minimized'" />
                    <IconButton v-if="!phone" :icon="size === 'maximized' ? 'collapse-content' : 'expand-content'" :label="size === 'maximized' ? 'Restore dialog size' : 'Maximize dialog'" @click="action('maximize')" />
                    <Menu v-else label="File actions" :items="menuItems" @select="action"><template #trigger><IconButton icon="menu" label="File actions" /></template></Menu>
                    <IconButton icon="close" label="Close dialog" @click="open = false" />
                </div>
            </div>
            <div class="file-details">
                <span class="file-subtitle"><template v-if="metadata">{{ metadata.size }} bytes</template><template v-if="line"> · Line {{ line }}</template></span>
                <div v-if="index >= 0" class="file-actions">
                    <IconButton icon="back" label="Previous file" :disabled="index === 0" @click="step(-1)" />
                    <span>{{ index + 1 }} / {{ siblings.length }}</span>
                    <IconButton icon="forward" label="Next file" :disabled="index === siblings.length - 1" @click="step(1)" />
                </div>
                <div class="file-actions">
                    <template v-if="metadata?.kind === 'markdown'">
                        <IconButton icon="article" label="Rendered" :aria-pressed="!reader?.source" @click="reader && (reader.source = false)" />
                        <IconButton icon="code" label="Source" :aria-pressed="!!reader?.source" @click="reader && (reader.source = true)" />
                    </template>
                    <template v-if="!phone">
                        <IconButton icon="refresh" label="Refresh file" @click="action('refresh')" />
                        <IconButton v-if="metadata?.kind !== 'directory'" icon="download" label="Download file" :disabled="!metadata" @click="action('download')" />
                    </template>
                </div>
            </div>
        </header>
        <PageNav v-if="paging" :pager="pager" file />
        <ContainerFileReader v-if="props.container" ref="reader" :container="props.container" :path="path" :line="line" :controls="false" :hidden="hidden" @hidden-change="drawerHidden = $event" @swipe="step" @entry="metadata = $event" @navigate="navigate" />
        <p v-else role="alert">This session has no attributed container.</p>
    </Dialog>
</template>

<style scoped>
.file-header {
    position: sticky;
    top: 0;
    z-index: var(--md-layer-raised);
    background: var(--md-surface-container-high);
    border-bottom: 1px solid var(--md-outline-variant);
    padding: 0 var(--md-space-24) var(--md-space-8);
    /* Cover the dialog's side gutters so scrolled file text cannot show through. */
    margin: 0 calc(-1 * var(--md-space-24)) var(--md-space-16);
}
.file-heading, .file-details, .file-window-controls, .file-actions {
    display: flex;
    align-items: center;
    gap: var(--md-space-4);
}
.file-heading, .file-details { justify-content: space-between; }
.file-details { flex-wrap: wrap; }
.file-window-controls { flex: none; }
.file-subtitle {
    color: var(--md-on-surface-variant);
    font-size: var(--md-type-label-small-size);
    overflow-wrap: anywhere;
}
</style>
