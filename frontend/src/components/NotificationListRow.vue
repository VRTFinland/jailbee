<script setup lang="ts">
// One notification row of the quick-settings menu, active or archived: its mark,
// title and detail, its time, then Stop, its other actions and its X where they
// apply. Activating the row performs its primary action.
import {computed} from 'vue'
import ListRow from './ui/ListRow.vue'
import NotificationMark from './ui/NotificationMark.vue'
import NotificationTime from './ui/NotificationTime.vue'
import NotificationRowControls from './NotificationRowControls.vue'
import type {MenuItem} from './ui/Menu.vue'
import {rowControls, type NotificationKind, type NotificationRow, type RowAction} from '../actionNotifications'

const props = defineProps<{row: NotificationRow; now: number}>()
const emit = defineEmits<{run: [action: string]; stop: []; dismiss: []}>()

const MARK_LABELS: Record<NotificationKind, string> = {running: 'running', question: 'question', waiting: 'waiting', failed: 'failed', done: 'finished', cancelled: 'cancelled', message: 'message'}
const ACTION_ITEMS: Record<RowAction, Pick<MenuItem, 'label' | 'icon'>> = {
    answer: {label: 'Answer', icon: 'chat'}, open: {label: 'Open', icon: 'open-in-new'}, log: {label: 'Show log', icon: 'article'},
}
const controls = computed(() => rowControls(props.row))
const items = computed((): MenuItem[] => controls.value.actions.map(action => ({value: action, ...ACTION_ITEMS[action]})))
const primary = computed(() => controls.value.primary)
const primaryLabel = computed(() => primary.value ? `${ACTION_ITEMS[primary.value].label}: ${props.row.title}` : undefined)
const mark = computed(() => props.row.notice?.type === 'agent' ? 'message' : props.row.kind === 'message' || props.row.kind === 'cancelled' ? 'done' : props.row.kind)
</script>

<template>
    <ListRow class="notification-row" compact clamp-secondary :title="row.title" :secondary="row.detail" :data-kind="row.kind"
        :action="!!primary" :link-label="primaryLabel" @activate="emit('run', primary!)">
        <template #leading><NotificationMark :kind="mark" :label="MARK_LABELS[row.kind]" /></template>
        <template #trailing>
            <NotificationTime :at="row.notice?.created_at ?? row.entry?.timestamp" :now="now" />
            <NotificationRowControls :title="row.title" :items="items" :stop="controls.stop" :dismissable="!!controls.dismiss"
                @select="value => emit('run', value)" @stop="emit('stop')" @dismiss="emit('dismiss')" />
        </template>
    </ListRow>
</template>
