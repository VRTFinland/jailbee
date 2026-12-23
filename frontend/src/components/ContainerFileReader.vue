<script setup lang="ts">
import {nextTick, onBeforeUnmount, ref, watch} from "vue"
import {apiFetch, getToken} from "../api"
import Button from "./ui/Button.vue"
import IconButton from "./ui/IconButton.vue"
import ContainerFolderListing from "./ContainerFolderListing.vue"

import ArtifactPreview from "./ArtifactPreview.vue"
import {isHtml, type FileEntry, type FileMode, type FileSession} from "../fileTypes"
const props = withDefaults(defineProps<{container: string; path: string; line?: string; mode?: FileMode; session?: FileSession; controls?: boolean; hidden?: boolean; fetchEntry?: (path: string, hidden: boolean) => Promise<FileEntry>; rawBase?: string; imageUrl?: string}>(), {controls: true, line: ""})
const previewRefresh = ref(0)
// undefined while loading, null on failure, otherwise the routed entry.
const emit = defineEmits<{entry: [FileEntry | null | undefined]; navigate: [string, string?, FileMode?]; hiddenChange: [boolean]; swipe: [number]}>()
const entry = ref<FileEntry | null>(null)
const source = ref(false)
const error = ref("")
const downloadError = ref("")
const previewUrl = ref("")
const pdfViewerEnabled = navigator.pdfViewerEnabled
const hidden = ref(props.hidden ?? false)
watch(() => props.hidden, value => { if (value !== undefined && value !== hidden.value) { hidden.value = value; void refresh() } })
const activeTouches = new Set<number>()
let swipeStart: {x: number; y: number; id: number} | null = null
function pointerDown(event: PointerEvent) {
    if (event.pointerType !== "touch") return
    activeTouches.add(event.pointerId)
    swipeStart = event.isPrimary && activeTouches.size === 1
        ? {x: event.clientX, y: event.clientY, id: event.pointerId}
        : null
}
function pointerEnd(event: PointerEvent) {
    activeTouches.delete(event.pointerId)
    if (swipeStart?.id !== event.pointerId) return
    const dx = event.clientX - swipeStart.x, dy = event.clientY - swipeStart.y
    swipeStart = null
    if (event.type === "pointerup" && Math.abs(dx) >= 50 && Math.abs(dx) > Math.abs(dy)) {
        emit("swipe", dx < 0 ? 1 : -1)
    }
}
const root = ref<HTMLElement | null>(null)
let generation = 0
const markdownImages: string[] = []
function clearMarkdownImages() {
    for (const url of markdownImages.splice(0)) URL.revokeObjectURL(url)
}
async function hydrateImages(current: number) {
    const images = root.value?.querySelectorAll<HTMLImageElement>('img[data-container-image]') ?? []
    await Promise.all(Array.from(images, async img => {
        const path = img.dataset.containerImage!
        try {
            const value = await blob(true, path, true)
            if (current !== generation || !root.value?.contains(img)) return
            const url = URL.createObjectURL(value)
            markdownImages.push(url)
            img.src = url
        } catch {
            if (current !== generation || !root.value?.contains(img)) return
            const link = document.createElement('a')
            link.textContent = img.alt || path
            link.href = `/#/containers/${encodeURIComponent(props.container)}/files?${new URLSearchParams({file: path})}`
            link.dataset.containerFile = path
            img.replaceWith(link)
        }
    }))
}
const messages: Record<string, string> = {
    not_found: "File not found.", permission_denied: "Permission denied.",
    too_large: "This file exceeds the download size limit.", container_stopped: "Container stopped.",
    feature_disabled: "Container files are disabled.", invalid_path: "Invalid file path.",
    unknown_size: "This file does not report its size and is over 1 MiB, so it cannot be downloaded.",
    transfers_busy: "Too many downloads are running. Try again when one has finished.",
    unsupported_type: "This entry is not a regular file.", invalid_output: "The container returned invalid file data.",
}
const filesBase = () => props.rawBase ?? `/api/containers/${encodeURIComponent(props.container)}/files`
function errorMessage(cause: unknown, fallback: string) {
    const code = /"code"\s*:\s*"([a-z_]+)"/.exec(String(cause))?.[1]
    return messages[code ?? ""] ?? fallback
}
function rawUrl(inline = false, path = props.path) {
    const query = new URLSearchParams({path})
    if (inline) query.set("inline", "true")
    return `${filesBase()}/raw?${query}`
}
async function blob(inline = false, path = props.path, requireImage = false) {
    const token = getToken()
    const response = await fetch(props.imageUrl ?? rawUrl(inline, path), {cache: "no-store", headers: token ? {Authorization: `Bearer ${token}`} : {}})
    if (!response.ok) throw new Error(response.status === 413 ? '{"code":"too_large"}' : `Download failed (${response.status})`)
    if (requireImage && !/^image\//i.test(response.headers.get("Content-Type") ?? "")) throw new Error("Not a viewable image")
    return response.blob()
}
function clearPreview() {
    if (previewUrl.value) URL.revokeObjectURL(previewUrl.value)
    previewUrl.value = ""
}
/** Hand a URL to the browser's download manager, without leaving the page. */
function save(url: string, name: string) {
    const link = document.createElement("a")
    link.href = url
    link.download = name
    link.click()
}
async function download() {
    downloadError.value = ""
    try {
        const name = entry.value?.path.split("/").pop() || "download"
        if (props.imageUrl) {
            // An image from the transcript: small, and already read for display.
            const url = URL.createObjectURL(await blob())
            save(url, name)
            setTimeout(() => URL.revokeObjectURL(url), 0)
            return
        }
        // Files can be larger than memory, so the browser streams them to disk
        // itself. It cannot send the token; the ticket in this URL stands in once.
        const {url} = await apiFetch<{url: string}>(`${filesBase()}/download-ticket`, {method: "POST", body: JSON.stringify({path: props.path})})
        save(url, name)
    } catch (cause) { downloadError.value = errorMessage(cause, "Unable to download this file.") }
}
async function refresh() {
    const current = ++generation
    previewRefresh.value++
    activeTouches.clear()
    swipeStart = null
    clearPreview()
    clearMarkdownImages()
    entry.value = null
    emit("entry", undefined)
    error.value = ""
    downloadError.value = ""
    try {
        const query = new URLSearchParams({path: props.path, show_hidden: String(hidden.value)})
        const image = props.imageUrl ? await blob(true, props.path, true) : null
        if (current !== generation) return
        const data: FileEntry = image ? {kind: 'image', path: props.path, size: image.size, mtime: 0} : await (props.fetchEntry
            ? props.fetchEntry(props.path, hidden.value)
            : apiFetch<FileEntry>(`/api/containers/${encodeURIComponent(props.container)}/files/entry?${query}`))
        if (current !== generation) return
        entry.value = data
        emit("entry", data)
        if (data.kind === "image" || data.kind === "pdf") {
            const result = image ?? await blob(true)
            if (current === generation) previewUrl.value = URL.createObjectURL(data.kind === "pdf" ? new Blob([result], {type: "application/pdf"}) : result)
        }
        await nextTick()
        scrollToLine()
        if (data.kind === 'markdown' && !source.value) void hydrateImages(current)
    } catch (cause) {
        if (current !== generation) return
        if (!entry.value) emit("entry", null)
        error.value = errorMessage(cause, "Unable to read this file.")
    }
}
function selected(n: number) {
    const match = /^(\d+)(?:-(\d+))?$/.exec(props.line)
    return !!match && n >= Number(match[1]) && n <= Number(match[2] ?? match[1])
}
function scrollToLine() {
    const target = root.value?.querySelector<HTMLElement>(".selected")
    if (!target) return
    let parent = target.parentElement
    while (parent && parent.scrollHeight <= parent.clientHeight) parent = parent.parentElement
    if (parent && parent !== document.body && parent !== document.documentElement) {
        const zoom = parseFloat(getComputedStyle(document.documentElement).zoom) || 1
        parent.scrollTop += (target.getBoundingClientRect().top - parent.getBoundingClientRect().top) / zoom - parent.clientHeight / 2
    } else {
        window.scrollTo(0, window.scrollY + target.getBoundingClientRect().top - window.innerHeight / 2)
    }
}
function navigate(event: MouseEvent) {
    const anchor = (event.target as Element).closest<HTMLAnchorElement>("a[data-container-file]")
    if (!anchor || event.defaultPrevented || event.button !== 0 || event.ctrlKey || event.metaKey || event.shiftKey || event.altKey) return
    event.preventDefault()
    if (anchor.dataset.mode === 'preview') emit("navigate", anchor.dataset.containerFile!, anchor.dataset.line, 'preview')
    else emit("navigate", anchor.dataset.containerFile!, anchor.dataset.line)
}
const startsInSource = () => props.mode === "source" || (props.mode !== "rendered" && !!props.line)
watch(() => [props.container, props.path, props.imageUrl, props.rawBase], () => { source.value = startsInSource(); void refresh() }, {immediate: true})
watch(() => [props.line, props.mode], () => { source.value = startsInSource(); void nextTick(scrollToLine) })
watch(source, () => { clearMarkdownImages(); void nextTick(() => { scrollToLine(); if (!source.value) void hydrateImages(generation) }) })
onBeforeUnmount(() => { generation++; clearPreview(); clearMarkdownImages() })
defineExpose({refresh, download, source})
</script>

<template>
    <div ref="root" class="file-reader">
        <div v-if="controls && entry" class="file-controls">
            <template v-if="entry.kind === 'markdown'">
                <IconButton icon="article" label="Rendered" :aria-pressed="!source" @click="source = false" />
                <IconButton icon="code" label="Source" :aria-pressed="source" @click="source = true" />
            </template>
            <IconButton icon="refresh" label="Refresh" @click="refresh" />
            <IconButton v-if="entry.kind !== 'directory'" icon="download" label="Download" @click="download" />
        </div>
        <p v-if="downloadError" role="alert">{{ downloadError }}</p>
        <ArtifactPreview v-if="mode === 'preview' && isHtml(path) && !rawBase && !imageUrl" :container="container" :path="path" :session="session" :refresh="previewRefresh" />
        <p v-else-if="error" role="alert">{{ error }}</p>
        <p v-else-if="!entry || ((entry.kind === 'pdf' || entry.kind === 'image') && !previewUrl)" role="status">Loading file...</p>
        <ContainerFolderListing v-else-if="entry.kind === 'directory'" :container="container" :path="entry.path" :hidden="hidden" :entries="entry.entries || []" :total="entry.total || 0" :truncated="entry.truncated || false" @navigate="emit('navigate', $event)" @hidden-change="hidden = $event; emit('hiddenChange', $event); refresh()" />
        <div v-else-if="entry.kind === 'markdown' && !source" class="markdown" @click="navigate" v-html="entry.html" />
        <div v-else-if="entry.kind === 'image' && previewUrl && imageUrl" class="image-inspection" tabindex="0" role="region" aria-label="Original size image, scroll to inspect">
            <img :src="previewUrl" :alt="entry.path">
        </div>
        <img v-else-if="entry.kind === 'image' && previewUrl" :src="previewUrl" :alt="entry.path" class="file-image" @pointerdown="pointerDown" @pointerup="pointerEnd" @pointercancel="pointerEnd" @lostpointercapture="pointerEnd">
        <template v-else-if="entry.kind === 'pdf'">
            <iframe v-if="previewUrl && pdfViewerEnabled" :src="previewUrl" :title="entry.path" class="file-pdf" />
            <div v-else-if="previewUrl" class="file-info">
                <a :href="previewUrl" target="_blank" rel="noopener noreferrer">Open in new tab</a>
                <Button variant="tonal" @click="download">Download</Button>
            </div>
        </template>
        <div v-else-if="entry.kind === 'text' || entry.kind === 'markdown'" class="file-source highlight" :style="{'--line-digits': `${String(entry.lines?.length || 1).length}ch`}">
            <div v-for="(lineHtml, index) in entry.lines" :key="index" :data-line="index + 1" :class="{selected: selected(index + 1)}" class="file-line"><span class="line-number">{{ index + 1 }}</span><code v-html="lineHtml || ' '" /></div>
        </div>
        <div v-else-if="entry.kind !== 'image'" class="file-info">
            <p>{{ entry.path.split('/').pop() }} · {{ entry.size }} bytes</p>
            <p>{{ entry.too_large ? 'File exceeds the view size limit.' : 'Binary file.' }}</p>
            <Button variant="tonal" @click="download">Download</Button>
        </div>
    </div>
</template>

<style scoped>
.file-controls { display: flex; flex-wrap: wrap; gap: var(--md-space-4); }
.markdown { max-width: var(--content-width, var(--md-layout-content-max)); margin-inline: auto; }
.file-source { max-width: var(--content-width, var(--md-layout-content-max)); margin-inline: auto; }
.file-line { display: grid; grid-template-columns: auto minmax(0, 1fr); font-family: var(--md-font-mono); font-size: var(--font-size-code); }
.file-line.selected { background: var(--md-primary-container); color: var(--md-on-primary-container); }
.file-line code { min-width: 0; white-space: pre-wrap; overflow-wrap: anywhere; padding-inline-start: var(--md-space-16); text-indent: calc(-1 * var(--md-space-16)); }
.line-number { width: var(--line-digits); box-sizing: content-box; text-align: right; color: var(--md-on-surface-variant); padding-inline: var(--md-space-8); user-select: none; }
.file-image { max-width: 100%; height: auto; touch-action: pan-y pinch-zoom; }
.image-inspection { overflow: auto; max-height: var(--md-layout-image-full-height); }
.image-inspection img { display: block; max-width: none; height: auto; }
.file-pdf { width: 100%; height: var(--md-layout-image-full-height); border: 0; }
.file-info { padding: var(--md-space-16); }
</style>
