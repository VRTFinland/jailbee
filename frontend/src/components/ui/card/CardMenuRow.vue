<script setup lang="ts">
import {computed, useId} from "vue"
import type {ContainerRow} from "../../../protocol"
import Icon from "../Icon.vue"
import ListRow from "../ListRow.vue"
import SessionPill from "../SessionPill.vue"
import Spinner from "../Spinner.vue"
import StatusChip from "../StatusChip.vue"
import {sessionsTooltip} from "../sessionLabel"
import {containerStatus, sortSessions} from "../status"
import {MORE_SESSIONS, SESSIONS_UNKNOWN} from "./cardSessions"

/** A container as one menu item: a single button that opens its submenu. */
const props = defineProps<{row: ContainerRow; current?: boolean; expanded?: boolean; working?: string}>()
defineEmits<{open: [event: MouseEvent]}>()
const descriptionId = useId()
const status = computed(() => containerStatus(props.row))
const sessions = computed(() => sortSessions(props.row.card?.sessions ?? []))
const unread = computed(() => props.row.card?.sessions_known === false)
const facts = computed(() => [
    props.current && "this container", props.working,
    props.row.child && `State: ${props.row.child.state}`,
    props.row.child?.runner && `Runner: ${props.row.child.runner}`,
].filter(Boolean).join(" · "))
</script>

<template>
    <ListRow class="container-menu-row" action one-line :submenu="row.name" :expanded="expanded" :selected="current" :link-label="row.short_name" :link-description="descriptionId"
        :data-container="row.name" :data-state="row.state" @activate="$emit('open', $event)">
        <template #leading><Spinner v-if="working" /><StatusChip v-else v-bind="status" icon-only /></template>
        <template #title>
            <span class="row-name" :title="row.name"><span v-if="row.orchestrator" class="helm" aria-hidden="true">⎈</span><Icon v-else-if="row.child" name="child" size="small" />{{ row.short_name }}</span>
            <span v-if="facts" class="row-facts">{{ facts }}</span>
        </template>
        <template #trailing>
            <span :id="descriptionId" class="row-status">
                <span class="row-words">{{ [status.label ?? status.status, facts, sessionsTooltip(sessions), unread && (sessions.length ? MORE_SESSIONS : SESSIONS_UNKNOWN)].filter(Boolean).join('; ') }}</span>
                <SessionPill v-if="sessions[0]" aria-hidden="true" :state="sessions[0].state" :age="sessions[0].activity_age_seconds" :recent-idle="sessions[0].recent_idle" :agent="sessions[0].agent" />
                <span v-else-if="unread" aria-hidden="true">?</span>
                <span v-if="sessions.length > 1" aria-hidden="true">+{{ sessions.length - 1 }}</span>
            </span>
            <Icon name="forward" size="small" />
        </template>
    </ListRow>
</template>

<style scoped>
.row-name { display: flex; align-items: center; gap: var(--md-space-4); font-family: var(--md-font-mono); }
.helm { color: var(--md-primary); }
.row-facts { display: block; overflow: hidden; color: var(--md-on-surface-variant); font-size: var(--md-type-label-small-size); line-height: var(--md-type-label-small-line-height); text-overflow: ellipsis; }
.row-status { position: relative; display: inline-flex; align-items: center; gap: var(--md-space-4); font-size: var(--md-type-label-small-size); }
/* The description's words are for assistive technology; the marks carry them on screen. */
.row-words { position: absolute; width: 1px; height: 1px; overflow: hidden; clip-path: inset(50%); white-space: nowrap; }
</style>
