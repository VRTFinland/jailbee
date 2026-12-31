<script setup lang="ts">
import {computed} from "vue"
import {splitName} from "./card/cardFormat"

/**
 * A name on one line, cut in the middle when it does not fit, so that the end,
 * which often tells containers apart, stays visible. For monospace text.
 */
const props = defineProps<{name: string}>()
const parts = computed(() => splitName(props.name))
</script>

<template><span class="split-name"><span>{{ parts[0] }}</span><span v-if="parts[1]" class="tail"><bdi dir="ltr">{{ parts[1] }}</bdi></span></span></template>

<style scoped>
.split-name { display: flex; min-width: 0; overflow: hidden; white-space: nowrap; }
.split-name > span { overflow: hidden; text-overflow: ellipsis; }
/* Whole letters only: a part of one would stand as a gap before the tail. The
   fractions absorb rounded widths, which would otherwise drop a letter, both
   in a cut name and in one that just fits. Without room for the head and its
   ellipsis, the tail loses its beginning instead, so that a cut always shows:
   right-to-left puts the ellipsis there. */
.split-name > :first-child:not(:only-child) { flex: none; max-width: calc(max(0%, round(down, 100% - 7.02ch, 1ch)) + min(0.05ch, max(0%, round(down, 100% - 7.02ch, 1ch)))); }
.split-name > .tail { flex: none; width: 7.1ch; max-width: min(100%, 6.9ch + min(0.2ch, max(0%, round(down, 100% - 7.02ch, 1ch)))); direction: rtl; text-align: left; }
</style>
