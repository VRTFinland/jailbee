<script setup lang="ts">
withDefaults(defineProps<{kind?: "user" | "assistant" | "thinking" | "orphan" | "queued"; meta?: boolean}>(), {kind: "assistant", meta: false})
</script>

<template>
    <section class="entry" :class="[kind, {meta}]"><span v-if="kind === 'queued'" class="queued-label">queued</span><slot /></section>
</template>

<style scoped>
/* Long unbreakable tokens (URLs, identifiers) wrap inside the entry, and wide
   blocks scroll in their own box, so no entry can widen the page. */
.entry {
    min-width: 0;
    max-width: 100%;
    overflow-wrap: anywhere;
}
.entry :deep(pre),
.entry :deep(table) {
    max-width: 100%;
    overflow-x: auto;
}
.entry :deep(table) {
    display: block;
}
.user, .queued {
    padding: var(--md-space-8) var(--md-space-16);
    background: var(--md-primary-container);
    color: var(--md-on-primary-container);
    border: 1px solid var(--md-hairline);
    border-radius: var(--md-shape-medium);
}
.queued { opacity: var(--md-context-opacity); border-style: dashed; }
.queued-label { display: block; font-size: var(--md-type-label-small-size); }
[data-theme="eink"] .queued, [data-profile="eink"] .queued { opacity: 1; background: var(--md-surface); color: var(--md-on-surface); }
.meta {
    background: transparent;
    color: var(--md-on-surface-variant);
    border-color: var(--md-outline-variant);
    font-size: var(--md-type-body-small-size);
}
.entry :deep(.question-highlight) {
    outline: var(--md-focus-ring-width) solid var(--md-primary);
    outline-offset: var(--md-space-4);
    background: var(--md-primary-container);
    color: var(--md-on-primary-container);
}
.entry :deep([data-question-option]) { display: block; }
.entry :deep(.question-option-selected) { background: var(--md-primary); color: var(--md-on-primary); font-weight: var(--md-type-emphasis-weight); }
.entry :deep(.question-option-selected code) {
    color: inherit;
    background: color-mix(in srgb, currentColor var(--md-selected-code-tint), transparent);
}
.entry :deep(.question-option-selected a),
.entry :deep([data-answer-option]:hover a) { color: inherit; text-decoration: underline; }
[data-theme="eink"] .entry :deep(.question-option-selected code),
[data-profile="eink"] .entry :deep(.question-option-selected code) {
    background: transparent;
    outline: var(--md-selected-code-outline) solid currentColor;
}
.orphan { color: var(--md-on-surface-variant); }
.thinking {
    padding-left: var(--md-space-16);
    border-left: 2px solid var(--md-outline-variant);
    color: var(--md-on-surface-variant);
    font-style: italic;
}
.thinking:has(> .disclosure-body) {
    padding-left: 0;
    border-left: 0;
}
.thinking :deep(.thinking-body) {
    padding: var(--md-space-8) var(--md-space-16);
}
.thinking :deep(.thinking-body > p) {
    margin: 0;
}
</style>
