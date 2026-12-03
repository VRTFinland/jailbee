<script setup lang="ts">
import {computed} from "vue"
import Button from "./ui/Button.vue"
import StatusChip from "./ui/StatusChip.vue"
import {agentStatus, compactAge, sessionGlyph} from "./ui/status"

const props = defineProps<{state: string | null; age: number | null}>()
const emit = defineEmits<{open: [origin: HTMLElement, header: string]}>()
const status = computed(() => agentStatus(props.state))
const header = computed(() => status.value
    ? `${sessionGlyph(status.value.status)} ${status.value.label}${props.age !== null ? ` · ${compactAge(props.age)}` : ""}`
    : "")
</script>

<template>
    <Button v-if="status" variant="text" narrow :aria-label="header" :title="header" aria-haspopup="dialog"
        @click="emit('open', $event.currentTarget as HTMLElement, header)">
        <StatusChip :status="status.status" :label="header" icon-only pulse aria-hidden="true" />
    </Button>
</template>
