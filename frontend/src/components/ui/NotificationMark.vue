<script setup lang="ts">
// The leading mark of a notification row or summary row (#195): one place maps
// a notification kind to its symbol and colour role. Decorative unless `label`
// names it.
import {computed} from "vue"
import Icon from "./Icon.vue"
import Spinner from "./Spinner.vue"
import type {IconName} from "./material-symbols/paths"

export type NotificationMarkKind = "running" | "question" | "waiting" | "failed" | "done" | "cancelled" | "message"
const props = defineProps<{kind: NotificationMarkKind; label?: string}>()
const MARKS: Record<Exclude<NotificationMarkKind, "running">, {icon: IconName; tone: "primary" | "error" | "neutral"}> = {
    question: {icon: "help", tone: "primary"},
    message: {icon: "campaign", tone: "primary"},
    waiting: {icon: "waiting", tone: "primary"},
    failed: {icon: "error", tone: "error"},
    done: {icon: "success", tone: "neutral"},
    cancelled: {icon: "remove", tone: "neutral"},
}
const mark = computed(() => props.kind === "running" ? null : MARKS[props.kind])
</script>

<template>
    <Spinner v-if="!mark" :label="label" />
    <Icon v-else :name="mark.icon" size="small" :tone="mark.tone" :label="label" />
</template>
