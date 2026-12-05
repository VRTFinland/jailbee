<script setup lang="ts">
import {notificationTypes, type NotificationSettings} from '../browserNotifications'
import type {UserNotificationType} from '../protocol'
import Switch from './ui/Switch.vue'

defineProps<{settings: NotificationSettings; disabled?: boolean; desktopDisabled?: boolean}>()
const emit = defineEmits<{change: [column: 'toast_types' | 'enabled_types', type: UserNotificationType, enabled: boolean]}>()
</script>

<template>
    <div class="notification-fields">
        <strong>Type</strong><strong>Toast</strong><strong>Desktop</strong>
        <template v-for="item in notificationTypes" :key="item.type">
            <span>{{ item.label }}</span>
            <Switch :label="`${item.label} Toast`" :model-value="settings.toast_types.includes(item.type)" :disabled="disabled" @update:model-value="emit('change', 'toast_types', item.type, $event)" />
            <Switch :label="`${item.label} Desktop`" :model-value="settings.enabled_types.includes(item.type)" :disabled="disabled || desktopDisabled" @update:model-value="emit('change', 'enabled_types', item.type, $event)" />
        </template>
    </div>
</template>

<style scoped>
.notification-fields {
    display: grid;
    grid-template-columns: minmax(0, 1fr) auto auto;
    align-items: center;
    gap: var(--md-space-8);
}
</style>
