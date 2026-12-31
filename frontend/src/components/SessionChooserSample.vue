<script setup lang="ts">
import {ref} from "vue"
import type {CardSession} from "../protocol"
import Button from "./ui/Button.vue"
import SessionChooser from "./ui/SessionChooser.vue"

/** The Gallery's session chooser: live rows, one refused for its identity, and the session being read, which has ended, or may have when some agents were not read. */
defineProps<{incomplete?: boolean}>()
const SESSIONS: CardSession[] = [
    {agent: "claude", state: "waiting", activity_age_seconds: 840, state_age_seconds: 840, session_id: "sample-waiting", identity: "unique", title: "Review the migration", model: "claude-opus-5-6", route: {source: "native", route: null, profile: null, builtin: false}},
    {agent: "codex", state: "busy", activity_age_seconds: 5, state_age_seconds: 120, session_id: null, identity: "missing", title: "Run the targeted tests"},
]
const open = ref(false)
const trigger = ref<HTMLElement>()
</script>

<template>
    <span ref="trigger"><Button @click="open = true">{{ incomplete ? "Open incomplete session chooser" : "Open session chooser" }}</Button></span>
    <SessionChooser v-model:open="open" name="billing-api" prefix="sample" :sessions="SESSIONS" :incomplete="incomplete" :anchor="trigger"
        :current="{agent: 'claude', session_id: 'sample-ended', title: 'Plan the billing change'}" />
</template>
