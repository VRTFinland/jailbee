<script setup lang="ts">
import {computed} from "vue"
import {NOT_CONNECTED} from "../../dashboard"
import Icon from "./Icon.vue"

/**
 * The one notice of state that is no longer current, on every surface that
 * shows such state. `reason` is the dashboard's own (`Dashboard.staleReason`).
 */
const props = defineProps<{reason: string}>()
const title = computed(() => props.reason === NOT_CONNECTED ? "Disconnected" : "Not up to date")
const cause = computed(() => props.reason === NOT_CONNECTED ? "" : ` (${props.reason})`)
</script>

<template>
    <p class="stale-notice" data-stale-notice>
        <Icon :name="reason === NOT_CONNECTED ? 'link-off' : 'warning'" size="small" />
        <span><strong>{{ title }}</strong> · Showing the last known values{{ cause }}. Changes are disabled.</span>
    </p>
</template>

<style scoped>
.stale-notice {
    display: flex;
    align-items: center;
    gap: var(--md-space-8);
    margin: 0;
    padding: var(--md-space-8) var(--md-space-12);
    background: var(--md-error-container);
    color: var(--md-on-error-container);
    border: 1px dashed var(--md-on-error-container);
    border-radius: var(--md-shape-small);
    font-size: var(--md-type-body-small-size);
    line-height: var(--md-type-body-small-line-height);
}
.stale-notice svg { flex: none; }
.stale-notice span { min-width: 0; overflow-wrap: anywhere; }
</style>
