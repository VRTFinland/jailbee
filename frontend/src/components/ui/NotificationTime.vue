<script setup lang="ts">
import {computed} from 'vue'
import {useClock} from '../../composables/useClock'

const props = defineProps<{at?: string | null; now?: number; relativeDays?: boolean}>()
const now = useClock(() => props.now)
const date = computed(() => props.at ? new Date(props.at) : null)
const valid = computed(() => date.value !== null && Number.isFinite(date.value.getTime()))
const relative = computed(() => {
    if (!valid.value) return ''
    const seconds = Math.max(0, Math.floor((now.value - date.value!.getTime()) / 1000))
    if (seconds < 60) return 'just now'
    if (seconds < 3600) return `${Math.floor(seconds / 60)} min ago`
    if (seconds <= 86400) return `${Math.floor(seconds / 3600)} hr ago`
    if (props.relativeDays && seconds < 7 * 86400) {
        const days = Math.floor(seconds / 86400)
        return `${days} ${days === 1 ? 'day' : 'days'} ago`
    }
    return date.value!.toLocaleDateString()
})
</script>

<template>
    <time v-if="valid" class="notification-time" :datetime="at!" :title="date!.toLocaleString()">{{ relative }}</time>
</template>

<style scoped>
.notification-time { position: relative; color: var(--md-on-surface-variant); font-size: var(--md-type-label-small-size); line-height: var(--md-type-label-small-line-height); white-space: nowrap; }
</style>
