<script setup lang="ts">
// The empty outlined stand-in for a session that has no state (a session that
// is no longer live), so its row lines up with rows that show a real
// `SessionPill`. It reserves a glyph box and a two-character age, invisibly.
</script>

<template>
    <span class="session-pill session-pill-placeholder ui-pill" role="img" aria-label="No status" title="No status"
        ><span class="session-pill-glyph" aria-hidden="true"></span
        ><span class="session-pill-age" aria-hidden="true">00m</span></span>
</template>

<style src="./pill.css"></style>
<style scoped>
.session-pill-placeholder { gap: var(--md-space-4); }
.session-pill-glyph { display: inline-flex; width: var(--md-icon-extra-small); height: var(--md-type-label-small-line-height); }
.session-pill-age { visibility: hidden; }
</style>
