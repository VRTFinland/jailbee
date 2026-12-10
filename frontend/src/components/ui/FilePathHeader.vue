<script setup lang="ts">
import {computed} from "vue"
import Button from "./Button.vue"
import Menu from "./Menu.vue"

const props = defineProps<{path: string; href?: (path: string) => string}>()
const emit = defineEmits<{navigate: [path: string]}>()
const crumbs = computed(() => {
    const root = props.path.startsWith("~/") ? "~/" : "/"
    const parts = props.path.slice(root === "~/" ? 2 : 0).split("/").filter(Boolean)
    return [{label: root, path: root}, ...parts.map((label, index) => ({label, path: root + parts.slice(0, index + 1).join("/")}))]
})
const parent = computed(() => crumbs.value.length > 2 ? crumbs.value[crumbs.value.length - 2] : null)
const ancestors = computed(() => crumbs.value.slice(0, parent.value && props.href ? -2 : -1).map(crumb => ({value: crumb.path, label: crumb.path})))
const current = computed(() => crumbs.value[crumbs.value.length - 1])
function follow(event: MouseEvent, path: string) {
    if (event.defaultPrevented || event.button !== 0 || event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) return
    event.preventDefault()
    emit('navigate', path)
}
</script>

<template>
    <nav aria-label="File breadcrumb" class="file-breadcrumb" data-file-path-header>
        <Menu v-if="ancestors.length" label="Ancestor directories" :items="ancestors" @select="emit('navigate', $event)">
            <template #trigger><Button variant="text" narrow aria-label="Ancestor directories" title="Ancestor directories">…</Button></template>
        </Menu>
        <template v-if="parent"><span aria-hidden="true">/</span><a v-if="href" class="file-parent ui-focus-ring" :href="href(parent.path)" :title="parent.path" @click="follow($event, parent.path)"><span>{{ parent.label }}</span></a><span v-else class="file-parent" :title="parent.path">{{ parent.label }}</span></template>
        <span v-if="ancestors.length" aria-hidden="true">/</span>
        <span class="file-current" :title="current.label">{{ current.label }}</span>
    </nav>
</template>

<style scoped>
.file-breadcrumb {
    display: flex;
    align-items: center;
    gap: var(--md-space-4);
    min-width: 0;
    flex: 1;
    font-size: var(--md-type-body-medium-size);
}
.file-current, .file-parent, .file-parent span {
    min-width: 0;
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
}
.file-parent:is(a) {
    display: inline-flex;
    align-items: center;
    min-height: var(--md-target-min);
    min-width: var(--md-target-min);
    padding: 0 var(--md-space-8);
    color: var(--md-primary);
}
.file-current { font-weight: var(--md-type-emphasis-weight); }
</style>
