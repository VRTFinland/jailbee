<script setup lang="ts">
import {computed, onBeforeUnmount, onMounted, ref, watch} from "vue"
import {useRoute, useRouter} from "vue-router"
import {readItem, writeItem} from "../storage"
import {settings} from "../settings"
import Dialog from "./ui/Dialog.vue"
import Button from "./ui/Button.vue"
import IconButton from "./ui/IconButton.vue"
import Menu from "./ui/Menu.vue"
import ContainerFileReader from "./ContainerFileReader.vue"
import type {FileEntry} from "../fileTypes"

const props = defineProps<{container: string; line?: string}>()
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
function turnPage(event: Event, direction: number) {
    const target = event.currentTarget as HTMLElement
    const dialog = target.matches('[role="dialog"]') ? target : target.closest<HTMLElement>('[role="dialog"]')
    if (dialog) dialog.scrollTop += direction * dialog.clientHeight
}
function pageKey(event: KeyboardEvent) {
    if (settings.displayProfile !== "eink" || event.ctrlKey || event.metaKey || event.altKey) return
    if (event.key !== "PageUp" && event.key !== "PageDown") return
    event.preventDefault()
    event.stopPropagation()
    turnPage(event, event.key === "PageDown" ? 1 : -1)
}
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
const crumbs = computed(() => {
    const parts = path.value.split("/").filter(Boolean)
    return [{label: "/", path: "/"}, ...parts.map((label, index) => ({label, path: "/" + parts.slice(0, index + 1).join("/")}))]
})
const ancestors = computed(() => crumbs.value.slice(0, -1).map(crumb => ({value: crumb.path, label: crumb.path})))
const parent = computed(() => crumbs.value.length > 2 ? crumbs.value[crumbs.value.length - 2] : null)
const current = computed(() => crumbs.value[crumbs.value.length - 1])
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
    <Dialog v-model:open="open" v-model:size="dialogSize" :title="path" :placement="phone ? 'sheet' : 'drawer'" :docked="!phone" flush preserve-scroll hide-header @keydown="pageKey">
        <header class="file-header">
            <div class="file-heading">
                <nav aria-label="File breadcrumb" class="file-breadcrumb">
                    <Menu v-if="ancestors.length" label="Ancestor directories" :items="ancestors" @select="navigate">
                        <template #trigger><Button variant="text" narrow aria-label="Ancestor directories">…</Button></template>
                    </Menu>
                    <template v-if="parent"><span aria-hidden="true">/</span><span class="file-parent" :title="parent.path">{{ parent.label }}</span></template>
                    <span v-if="ancestors.length" aria-hidden="true">/</span>
                    <span class="file-current" :title="current.label">{{ current.label }}</span>
                </nav>
                <div class="file-window-controls">
                    <IconButton icon="remove" label="Minimize dialog" @click="size = 'minimized'" />
                    <IconButton v-if="!phone" :icon="size === 'maximized' ? 'collapse-content' : 'expand-content'" :label="size === 'maximized' ? 'Restore dialog size' : 'Maximize dialog'" @click="action('maximize')" />
                    <Menu v-else label="File actions" :items="menuItems" @select="action"><template #trigger><IconButton icon="menu" label="File actions" /></template></Menu>
                    <IconButton icon="close" label="Close dialog" @click="open = false" />
                </div>
            </div>
            <div class="file-details">
                <span class="file-subtitle"><template v-if="metadata">{{ metadata.size }} bytes</template><template v-if="line"> · Line {{ line }}</template></span>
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
        <div v-if="settings.displayProfile === 'eink'" class="file-page-margins">
            <button class="file-page-margin previous" type="button" aria-label="Previous file page" tabindex="-1" @click="turnPage($event, -1)" />
            <button class="file-page-margin next" type="button" aria-label="Next file page" tabindex="-1" @click="turnPage($event, 1)" />
        </div>
        <ContainerFileReader v-if="props.container" ref="reader" :container="props.container" :path="path" :line="line" :controls="false" @entry="metadata = $event" @navigate="navigate" />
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
    margin: 0 calc(0 * var(--md-space-24) - var(--md-space-24)) var(--md-space-16);
}
.file-heading, .file-details, .file-window-controls, .file-actions {
    display: flex;
    align-items: center;
    gap: var(--md-space-4);
}
.file-heading, .file-details { justify-content: space-between; }
.file-details { flex-wrap: wrap; }
.file-window-controls { flex: none; }
.file-breadcrumb {
    display: flex;
    align-items: center;
    gap: var(--md-space-4);
    min-width: 0;
    flex: 1;
    font-size: var(--md-type-body-medium-size);
}
.file-current, .file-parent {
    min-width: 0;
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
}
.file-current { font-weight: var(--md-type-emphasis-weight); }
.file-subtitle {
    color: var(--md-on-surface-variant);
    font-size: var(--md-type-label-small-size);
    overflow-wrap: anywhere;
}
.file-page-margins {
    position: sticky;
    top: calc(var(--md-target-min) + var(--md-target-min));
    height: 0;
    z-index: var(--md-layer-raised);
    pointer-events: none;
}
.file-page-margin {
    position: absolute;
    top: 0;
    height: calc(100dvh - var(--title-bar-height) - var(--md-target-min) * 2 - var(--md-space-32));
    width: var(--md-layout-page-tap-zone);
    pointer-events: auto;
    background: none;
    border: none;
    padding: 0;
    z-index: var(--md-layer-raised);
}
.file-page-margin.previous { left: 0; }
.file-page-margin.next { right: 0; }
</style>
