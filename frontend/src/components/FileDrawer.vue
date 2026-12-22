<script setup lang="ts">
import {computed, onBeforeUnmount, onMounted, ref, watch} from "vue"
import {useRoute, useRouter} from "vue-router"
import {readItem, writeItem} from "../storage"
import {apiFetch} from "../api"
import {useFileStepping} from "../composables/useFileStepping"
import {settings} from "../settings"
import Dialog from "./ui/Dialog.vue"
import FilePathHeader from "./ui/FilePathHeader.vue"
import IconButton from "./ui/IconButton.vue"
import Icon from "./ui/Icon.vue"
import Menu from "./ui/Menu.vue"
import ContainerFileReader from "./ContainerFileReader.vue"
import PageNav from "./PageNav.vue"
import {usePager} from "../composables/usePager"
import {fileMode, isHtml, type FileEntry, type FileMode, type FileSession} from "../fileTypes"
import {attachmentDisplayName} from "../attachments"

const props = defineProps<{container: string; line?: string; hidden?: boolean; attachmentBase?: string; imageUrl?: string; session?: FileSession}>()
const route = useRoute()
const router = useRouter()
const upload = computed(() => !!props.attachmentBase && typeof route.query.attachment === "string")
const attachment = computed(() => upload.value || !!props.imageUrl)
const path = computed(() => props.imageUrl ? "Pasted image.png" : upload.value ? String(route.query.attachment) : typeof route.query.file === "string" ? route.query.file : "")
const displayPath = computed(() => upload.value ? attachmentDisplayName(path.value) ?? 'Attachment' : path.value)
const fetchAttachment = (path: string) => apiFetch<FileEntry>(`${props.attachmentBase}/entry?${new URLSearchParams({path})}`)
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
const metadata = ref<FileEntry | null>()
const drawerHidden = ref<boolean | null>(null)
const hidden = computed(() => drawerHidden.value ?? props.hidden ?? false)
watch(path, value => { if (!value) drawerHidden.value = null })
const {headerPath, siblings, index, truncated, status, step, onKeydown, refresh: refreshSiblings} = useFileStepping(
    computed(() => attachment.value ? "" : path.value), computed(() => props.container), hidden, metadata,
    next => { void router.replace(destination(next)) }, () => size.value !== "minimized",
)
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
watch([index, siblings], ([position, files]) => {
    const active = document.activeElement as HTMLElement | null
    if (!scroller()?.contains(active)) return
    if ((active?.getAttribute("aria-label") === "Next file" && position === files.length - 1 && position >= 0) ||
        (active?.getAttribute("aria-label") === "Previous file" && position === 0)) scroller()?.focus()
}, {flush: "sync"})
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
        const {file: _file, line: _line, attachment: _attachment, image: _image, mode: _mode, pageMode, pageLine, ...query} = route.query
        if (route.name === "container-files") {
            if (pageMode !== undefined) query.mode = pageMode
            if (pageLine !== undefined) query.line = pageLine
        }
        void router.replace({query, hash: route.hash})
    },
})
const mode = computed(() => fileMode(route.query.mode))
const html = computed(() => !attachment.value && isHtml(path.value))
function setMode(mode: FileMode) {
    void router.replace({query: {...route.query, mode}, hash: route.hash})
}
function destination(file: string, targetLine?: string, mode?: FileMode) {
    const {line: _line, mode: _mode, ...query} = route.query
    return {query: {...query, file, ...(targetLine ? {line: targetLine} : {}), ...(mode ? {mode} : {})}, hash: route.hash}
}
function navigate(file: string, targetLine?: string, mode?: FileMode) {
    if (attachment.value) return
    if (size.value === "minimized") size.value = restoredSize.value
    void router.push(destination(file, targetLine, mode))
}
function fullPageHref(file: string, query = {}) {
    return router.resolve({name: "container-files", params: {name: props.container, path: file.split("/").filter(Boolean)}, query: {...query, ...(file.startsWith("~/") ? {home: "1"} : {})}}).href
}
const openTabHref = computed(() => attachment.value || (html.value && props.session) ? router.resolve({query: {...route.query, mode: html.value ? mode.value : reader.value?.source ? "source" : "rendered"}, hash: route.hash}).href : props.container ? fullPageHref(path.value, {
    ...(line.value ? {line: line.value} : {}),
    ...(html.value ? {mode: mode.value ?? "source"} : metadata.value?.kind === "markdown" ? {mode: reader.value?.source ? "source" : "rendered"} : {}),
}) : undefined)
const menuItems = computed(() => [
    {value: "refresh", label: "Refresh file"},
    ...(metadata.value?.kind !== "directory" ? [{value: "download", label: "Download file", disabled: !metadata.value}] : []),
    {value: "maximize", label: size.value === "maximized" ? "Restore dialog size" : "Maximize dialog"},
])
function action(value: string) {
    if (value === "refresh") { refreshSiblings(); void reader.value?.refresh() }
    else if (value === "download") void reader.value?.download()
    else if (value === "maximize") size.value = size.value === "maximized" ? "normal" : "maximized"
}
</script>

<template>
    <Dialog v-model:open="open" v-model:size="dialogSize" :title="displayPath" :placement="phone ? 'sheet' : 'drawer'" :docked="!phone" flush preserve-scroll hide-header @keydown="onKeydown">
        <header ref="header" class="file-header">
            <div class="file-heading">
                <FilePathHeader :path="attachment ? displayPath : headerPath" :href="!attachment && props.container ? fullPageHref : undefined" @navigate="navigate" />
                <div class="file-window-controls">
                    <IconButton icon="remove" label="Minimize dialog" @click="size = 'minimized'" />
                    <IconButton v-if="!phone" :icon="size === 'maximized' ? 'collapse-content' : 'expand-content'" :label="size === 'maximized' ? 'Restore dialog size' : 'Maximize dialog'" @click="action('maximize')" />
                    <Menu v-else label="File actions" :items="menuItems" @select="action"><template #trigger><IconButton icon="menu" label="File actions" /></template></Menu>
                    <IconButton icon="close" label="Close dialog" @click="open = false" />
                </div>
            </div>
            <div class="file-details">
                <span class="file-subtitle"><template v-if="metadata">{{ metadata.size }} bytes</template><template v-if="line"> · Line {{ line }}</template></span>
                <div v-if="!attachment && metadata?.kind !== 'directory'" class="file-actions">
                    <IconButton icon="back" label="Previous file" :disabled="index <= 0" @click="step(-1)" />
                    <span role="status" aria-live="polite"><template v-if="index >= 0">{{ index + 1 }} / {{ siblings.length }}<template v-if="truncated"> (partial)</template></template><template v-else>{{ status }}</template></span>
                    <IconButton icon="forward" label="Next file" :disabled="index < 0 || index === siblings.length - 1" @click="step(1)" />
                </div>
                <div class="file-actions">
                    <a v-if="openTabHref" class="open-tab ui-state-layer ui-focus-ring" :href="openTabHref" target="_blank" rel="noopener noreferrer" aria-label="Open in new tab" title="Open in new tab"><Icon name="open-in-new" /></a>
                    <template v-if="html">
                        <IconButton icon="article" label="Preview" :aria-pressed="mode === 'preview'" @click="setMode('preview')" />
                        <IconButton icon="code" label="Source" :aria-pressed="mode !== 'preview'" @click="setMode('source')" />
                    </template>
                    <template v-else-if="metadata?.kind === 'markdown'">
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
        <ContainerFileReader v-if="props.container || attachment" ref="reader" :container="props.container" :path="path" :line="line" :mode="mode" :session="session" :fetch-entry="upload ? fetchAttachment : undefined" :raw-base="upload ? attachmentBase : undefined" :image-url="imageUrl" :controls="false" :hidden="hidden" @hidden-change="drawerHidden = $event" @swipe="step" @entry="metadata = $event" @navigate="navigate" />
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
.open-tab { display: inline-grid; place-items: center; width: var(--md-target-min); height: var(--md-target-min); border-radius: var(--md-shape-full); color: var(--md-on-surface-variant); }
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
