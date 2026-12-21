<script setup lang="ts">
import {ref} from "vue"
import ListRow from "./ui/ListRow.vue"
import Switch from "./ui/Switch.vue"
import type {DirectoryEntry} from "../fileTypes"

const props = defineProps<{path: string; container: string; entries: DirectoryEntry[]; total: number; truncated: boolean; hidden?: boolean}>()
const emit = defineEmits<{navigate: [path: string]; "hidden-change": [show: boolean]}>()
const hidden = ref(false)
function toggle(value: boolean) { hidden.value = value; emit("hidden-change", value) }
function entryPath(name: string) { return (props.path === '/' ? '' : props.path) + '/' + name }
function href(path: string) { return `/#/containers/${encodeURIComponent(props.container)}/files${path.split('/').map(encodeURIComponent).join('/')}` }
function activate(event: MouseEvent, path: string) {
    if (event.defaultPrevented || event.button !== 0 || event.ctrlKey || event.metaKey || event.shiftKey || event.altKey) return
    event.preventDefault()
    emit('navigate', path)
}
function age(mtime: number) {
    const days = Math.max(0, Math.floor((Date.now() / 1000 - mtime) / 86400))
    return days ? `${days}d ago` : "today"
}
</script>

<template>
    <section class="folder-listing">
        <div class="options"><span>Show hidden files</span><Switch :model-value="props.hidden ?? hidden" label="Show hidden files" @update:model-value="toggle" /></div>
        <p>Folders first, A–Z · {{ total }} items</p>
        <ul class="rows">
            <ListRow v-for="entry in entries" :key="entry.name" wrap :href="entry.navigable !== false ? href(entryPath(entry.name)) : undefined" :link-label="`Open ${entry.name}`" @activate="activate($event, entryPath(entry.name))">
                <template #title>
                    <template v-if="entry.navigable !== false"><span aria-hidden="true">{{ entry.type === 'directory' ? '▸' : '·' }}</span> {{ entry.name }}</template>
                    <span v-else title="This entry cannot be opened">{{ entry.name }} (cannot open)</span>
                </template>
                <template #secondary>{{ entry.size }} B · {{ age(entry.mtime) }}<span v-if="entry.symlink_target"> → {{ entry.symlink_target }}</span></template>
            </ListRow>
        </ul>
        <p v-if="truncated">Showing {{ entries.length }} of {{ total }}</p>
    </section>
</template>

<style scoped>
.folder-listing { padding: var(--md-space-16); color: var(--md-on-surface); }
.options { display: flex; align-items: center; gap: var(--md-space-8); flex-wrap: wrap; }
.rows { list-style: none; padding: 0; margin: 0; }
p { color: var(--md-on-surface-variant); font-size: var(--md-type-body-small-size); }
</style>
