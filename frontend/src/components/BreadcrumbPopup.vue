<script setup lang="ts">
import {computed, watch} from "vue"
import {useRoute} from "vue-router"
import type {ContainerRow, RepoRow} from "../protocol"
import Dialog from "./ui/Dialog.vue"
import MenuRow from "./ui/MenuRow.vue"
import ContainerCard from "./ui/ContainerCard.vue"
import SessionPill from "./ui/SessionPill.vue"
import {sortSessions} from "./ui/status"

const props = defineProps<{label: string; repo: RepoRow; row?: ContainerRow; session?: {agent: string; id: string} | null}>()
const open = defineModel<boolean>("open", {default: false})
const route = useRoute()
const containers = computed(() => [...props.repo.containers].sort((a, b) => Number(b.state === "Running") - Number(a.state === "Running")))
const sessions = computed(() => sortSessions(props.row?.card?.sessions ?? []).filter(s => s.session_id))
watch(() => route.fullPath, () => { open.value = false })
function navigate(event: KeyboardEvent) {
    if (!["ArrowDown", "ArrowUp", "Home", "End"].includes(event.key)) return
    const links = Array.from((event.currentTarget as HTMLElement).querySelectorAll<HTMLAnchorElement>("a[href]"))
    if (!links.length) return
    const index = links.indexOf(document.activeElement as HTMLAnchorElement)
    const next = event.key === "Home" ? 0 : event.key === "End" ? links.length - 1
        : (index + (event.key === "ArrowDown" ? 1 : -1) + links.length) % links.length
    event.preventDefault()
    event.stopPropagation()
    links[next]?.focus()
}
</script>

<template>
    <Dialog v-model:open="open" :title="label" placement="popover" hide-header @keydown="navigate">
        <template #trigger><slot /></template>
        <template #default="{close}">
            <template v-if="row">
                <ul class="cards"><ContainerCard :row="row" :prefix="repo.prefix" compact @navigate="close" @click.self="close" /></ul>
                <MenuRow heading section-start>Sessions</MenuRow>
                <MenuRow v-for="s in sessions" :key="`${s.agent}/${s.session_id}`"
                    :to="{name: 'session', params: {prefix: repo.prefix, agent: s.agent, sessionId: s.session_id}}"
                    :current="session?.agent === s.agent && session?.id === s.session_id"
                    @click="close">
                    <span class="session-name">{{ s.latest_task || s.agent }}</span>
                    <SessionPill :state="s.state" :age="s.activity_age_seconds" :agent="s.agent" :recent-idle="s.recent_idle" />
                </MenuRow>
                <MenuRow v-if="!sessions.length">No live sessions</MenuRow>
            </template>
            <template v-else>
                <MenuRow :to="{name: 'repo', params: {prefix: repo.prefix}}" icon="folder" @click="close">Repository view</MenuRow>
                <ul class="cards"><ContainerCard v-for="container in containers" :key="container.name" :row="container" :prefix="repo.prefix" compact @navigate="close" @click.self="close" /></ul>
                <MenuRow v-if="!containers.length">No containers</MenuRow>
            </template>
        </template>
    </Dialog>
</template>

<style scoped>
.cards { display: grid; gap: var(--md-space-8); list-style: none; margin: 0; padding: 0; }
.session-name { flex: 1; min-width: 0; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
</style>
