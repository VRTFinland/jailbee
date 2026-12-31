<script setup lang="ts">
import {computed} from "vue"
import type {CardExceptions} from "../../../protocol"
import Icon from "../Icon.vue"
import MountLetter from "../MountLetter.vue"
import {mountRow, mountTime} from "../exceptions"

/** A card's optional mounts: a folder, then letters with their time left, and the count of those without a place. */
const props = defineProps<{facts: CardExceptions | undefined}>()
const letters = computed(() => mountRow(props.facts?.mounts ?? []))
const known = computed(() => props.facts?.mounts_known !== false)
const empty = computed(() => letters.value.shown.length ? "" : props.facts && known.value ? "—" : "?")
</script>

<template>
    <span class="mounts" :class="{many: letters.hidden, crowded: letters.hiddenAttached > 9}" aria-hidden="true">
        <Icon name="folder" size="extra-small" class="folder" />
        <span v-if="empty" class="empty">{{ empty }}</span>
        <span v-for="mount in letters.shown" :key="mount.kind" class="kind" :data-mount="mount.kind"><MountLetter :mount="mount" :known="known" /><small>{{ mountTime(mount, known) }}</small></span>
        <span v-if="letters.hidden" class="kind rest" :data-attached="letters.hiddenAttached || undefined" data-mount-rest><span>+{{ letters.hidden }}</span><small>{{ !known ? "?" : letters.hiddenAttached ? `${letters.hiddenAttached} on` : "" }}</small></span>
    </span>
</template>

<style scoped>
.mounts { display: grid; grid-template-columns: auto repeat(4, minmax(0, 1fr)); align-items: center; gap: var(--md-container-card-inset); width: 100%; }
.mounts.many { grid-template-columns: auto repeat(3, minmax(0, 1fr)) minmax(min-content, 1.6fr); }
.kind { display: grid; grid-template-rows: var(--md-container-card-count-line) var(--md-container-card-note-line); justify-items: center; min-width: 0; font-size: var(--md-container-card-count); line-height: var(--md-container-card-count-line); }
.kind small { font-size: var(--md-container-card-note); white-space: nowrap; line-height: var(--md-container-card-note-line); }
.folder, .empty, .rest { color: var(--md-on-surface-variant); }
.empty { grid-column: 2 / -1; font-size: var(--md-container-card-count); }
.rest[data-attached] { background: var(--md-indicator-surface); color: var(--md-indicator-load-mid); font-weight: var(--md-type-emphasis-weight); }
/* The active cell brings its own text colour, so the count gives up its own surface. */
:global(.card-target[data-interactive]:is(:hover, :focus-visible) .mounts :is(.folder, .empty, .rest)) { background: none; color: inherit; }
/* `10 on` keeps its width. The letters' times then need the folder's place sooner. */
@container (max-width: 22rem) {
    .crowded .folder { display: none; }
    .mounts.crowded { grid-template-columns: repeat(3, minmax(0, 1fr)) minmax(min-content, 1.6fr); }
}
@container (max-width: 19rem) {
    .mounts { column-gap: var(--md-container-card-mount-gap); }
    .many .folder { display: none; }
    .mounts.many { grid-template-columns: repeat(3, minmax(0, 1fr)) minmax(min-content, 1.6fr); }
}
</style>
