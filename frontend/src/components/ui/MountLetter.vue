<script setup lang="ts">
import {computed} from "vue"
import type {CardMount} from "../../protocol"

/** A mount kind's letter. The server chooses both the letter and the level its colour stands for. */
const props = withDefaults(defineProps<{mount: CardMount
    /** False: whether it is attached was not read. */
    known?: boolean}>(), {known: undefined})
const level = computed(() => props.known === false || (props.mount.attached && props.mount.expiry_known === false) ? "unknown" : props.mount.level)
</script>

<template><span class="mount-letter" :data-level="level">{{ mount.letter }}</span></template>

<style scoped>
.mount-letter { font-weight: var(--md-type-emphasis-weight); }
.mount-letter[data-level="off"] { font-weight: normal; color: var(--md-outline); }
.mount-letter[data-level="short"] { color: var(--md-mount-short); }
.mount-letter[data-level="hour"] { color: var(--md-mount-hour); }
.mount-letter[data-level="hours"] { color: var(--md-mount-hours); }
.mount-letter[data-level="long"] { color: var(--md-mount-long); }
.mount-letter[data-level="unbounded"] { color: var(--md-mount-unbounded); }
/* E-ink has no hues: every attached letter is bold with a line under it, whose
   form is the time left (dotted under 15 min, dashed under 1 h, solid under
   4 h, wavy longer, double with no expiry). An off letter is plain. */
@scope ([data-theme="eink"]) to ([data-theme]) {
    .mount-letter[data-level="short"] { text-decoration: underline dotted; }
    .mount-letter[data-level="hour"] { text-decoration: underline dashed; }
    .mount-letter[data-level="hours"] { text-decoration: underline solid; }
    .mount-letter[data-level="long"] { text-decoration: underline wavy; }
    .mount-letter[data-level="unbounded"] { text-decoration: underline double; }
}
@scope ([data-profile="eink"]) to ([data-profile]) {
    .mount-letter[data-level="short"] { text-decoration: underline dotted; }
    .mount-letter[data-level="hour"] { text-decoration: underline dashed; }
    .mount-letter[data-level="hours"] { text-decoration: underline solid; }
    .mount-letter[data-level="long"] { text-decoration: underline wavy; }
    .mount-letter[data-level="unbounded"] { text-decoration: underline double; }
}
</style>
