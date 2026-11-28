<script setup lang="ts">
import {computed, ref} from "vue"
import ListRow from "./ui/ListRow.vue"
import Switch from "./ui/Switch.vue"

interface Entry {name: string; type: string; size: number; mtime: number; symlink_target: string | null; navigable?: boolean}
const props = defineProps<{path: string; entries: Entry[]; total: number; truncated: boolean}>()
const emit = defineEmits<{navigate: [path: string]; "hidden-change": [show: boolean]}>()
const hidden = ref(false)
const crumbs = computed(() => {
    const parts = props.path.split("/").filter(Boolean)
    return [{label: "/", path: "/"}, ...parts.map((label, i) => ({label, path: "/" + parts.slice(0, i + 1).join("/")}))]
})
function toggle(value: boolean) { hidden.value = value; emit("hidden-change", value) }
function age(mtime: number) {
    const days = Math.max(0, Math.floor((Date.now() / 1000 - mtime) / 86400))
    return days ? `${days}d ago` : "today"
}
</script>

<template>
    <section class="folder-listing">
        <nav aria-label="Folder path" class="breadcrumbs">
            <button v-for="crumb in crumbs" :key="crumb.path" type="button" :aria-label="`Open ${crumb.path}`" @click="emit('navigate', crumb.path)">{{ crumb.label }}</button>
        </nav>
        <div class="options"><span>Show hidden files</span><Switch :model-value="hidden" label="Show hidden files" @update:model-value="toggle" /></div>
        <p>Folders first, A–Z · {{ total }} items</p>
        <ul class="rows">
            <ListRow v-for="entry in entries" :key="entry.name" wrap>
                <template #title>
                    <button v-if="entry.navigable !== false" type="button" :aria-label="`Open ${entry.name}`" @click="emit('navigate', (path === '/' ? '' : path) + '/' + entry.name)"><span aria-hidden="true">{{ entry.type === 'directory' ? '▸' : '·' }}</span> {{ entry.name }}</button>
                    <span v-else :title="'This name cannot be opened'">{{ entry.name }} (cannot open)</span>
                </template>
                <template #secondary>{{ entry.size }} B · {{ age(entry.mtime) }}<span v-if="entry.symlink_target"> → {{ entry.symlink_target }}</span></template>
            </ListRow>
        </ul>
        <p v-if="truncated">Showing {{ entries.length }} of {{ total }}</p>
    </section>
</template>

<style scoped>
.folder-listing { padding: var(--md-space-16); color: var(--md-on-surface); }
.breadcrumbs, .options { display: flex; align-items: center; gap: var(--md-space-8); flex-wrap: wrap; }
.breadcrumbs button, .rows button { border: 0; background: transparent; color: inherit; font: inherit; cursor: pointer; padding: 0; overflow-wrap: anywhere; text-align: left; }
.breadcrumbs button { color: var(--md-primary); min-height: var(--md-target-min); }
.rows { list-style: none; padding: 0; margin: 0; }
p { color: var(--md-on-surface-variant); font-size: var(--md-type-body-small-size); }
</style>
