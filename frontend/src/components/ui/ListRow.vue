<script setup lang="ts">
// A list row (#167): a title, an optional secondary line, block content in
// the default slot (orchestration lines, `<dl>` cells) and a trailing slot (a
// StatusChip, a Switch, an IconButton). The selected row is tonal and carries
// `aria-current`; its outline is the hairline token, drawn only in e-ink,
// where the tonal fill is white. The row is 48px tall for a fine pointer and
// 56px for a coarse one.
//
// With `to`, the title is a router link whose hit area stretches over the
// whole row, with the state layer and focus ring on the row; `aria-current`
// moves to the link. Trailing controls and links in the body stay outside
// that link (no interactive content nested in an anchor) and above its area.
import type {RouteLocationRaw} from "vue-router"

const props = defineProps<{
    title?: string
    secondary?: string
    /** Clamp secondary text to two lines and expose its full value on hover. */
    clampSecondary?: boolean
    selected?: boolean
    to?: RouteLocationRaw
    href?: string
    /** Full-row activation for history-aware document navigation. */
    action?: boolean
    /** Let the body receive pointer events directly instead of stretching the title button over it. */
    directSurface?: boolean
    submenu?: string; expanded?: boolean
    /** Preserve supporting context in the route's accessible name. */
    linkLabel?: string
    /** Visible supporting status announced when the link receives focus. */
    linkDescription?: string
    /** Wrap long titles and trailing chips before the full-width body. */
    wrap?: boolean
    /** Keep the title and the trailing slot on one line that never wraps: the
     * title is cut with an ellipsis, the trailing slot takes at most half the
     * row, and the body goes below at full width. */
    oneLine?: boolean
    /** Supporting ancestor retained for orientation, not a primary result. */
    context?: boolean
    attention?: boolean
    /** Compact symmetric insets for full-width notification cards. */
    compact?: boolean
    /** Give the leading slot at least a session pill's width, so the titles of a list line up. */
    pillLeading?: boolean
    /** Something that is over, such as an ended session: a subdued, slanted title. */
    ended?: boolean
}>()
defineEmits<{activate: [event: MouseEvent]}>()

function clickBody(event: MouseEvent) {
    // Any live control keeps its own activation. Non-interactive card content
    // uses the same submenu button as the title and keyboard navigation.
    if (!props.submenu || event.defaultPrevented || !(event.target instanceof Element)) return
    const row = event.currentTarget as HTMLElement
    const control = event.target.closest('a, button, input, select, textarea, summary, label, [tabindex], [data-status-gesture]')
    if (!row.contains(control)) row.querySelector<HTMLButtonElement>(':scope > .list-row-title > button')?.click()
}
</script>

<template>
    <li class="list-row" :class="{selected, wrap, 'one-line': oneLine, 'filter-context': context, attention, linked: to !== undefined || href !== undefined || action, 'ui-state-layer': to !== undefined || href !== undefined || action}"
        :data-compact="compact || undefined" :data-pill-leading="pillLeading || undefined" :data-ended="ended || undefined" :data-direct-surface="directSurface || undefined" :aria-current="selected && to === undefined ? 'true' : undefined" @click="clickBody">
        <span v-if="$slots.leading" class="list-row-leading"><slot name="leading" /></span>
        <span class="list-row-title">
            <router-link v-if="to !== undefined" :to="to" class="list-row-link"
                :aria-label="linkLabel" :aria-describedby="linkDescription" :aria-current="selected ? 'true' : undefined"><slot name="title">{{ title }}</slot></router-link>
            <a v-else-if="href !== undefined" :href="href" class="list-row-link" :aria-label="linkLabel" @click="$emit('activate', $event)"><slot name="title">{{ title }}</slot></a>
            <button v-else-if="action" type="button" class="list-row-link" :data-submenu="submenu" :aria-expanded="submenu ? expanded : undefined" :aria-describedby="linkDescription" :aria-label="linkLabel" :aria-current="selected ? 'true' : undefined" @click="$emit('activate', $event)"><slot name="title">{{ title }}</slot></button>
            <slot v-else name="title">{{ title }}</slot>
        </span>
        <span v-if="secondary || $slots.secondary" class="list-row-secondary" :class="{'ui-clamp-secondary': clampSecondary}" :title="clampSecondary ? secondary : undefined"><slot name="secondary">{{
            secondary }}</slot></span>
        <div v-if="$slots.default" class="list-row-body"><slot /></div>
        <span v-if="$slots.trailing" class="list-row-trailing"><slot name="trailing" /></span>
    </li>
</template>

<style src="./state-layer.css"></style>
<style src="./clamp-secondary.css"></style>

<style scoped>
.list-row {
    display: grid;
    grid-template-columns: minmax(0, 1fr) auto;
    align-items: center;
    column-gap: var(--md-space-12);
    min-height: var(--md-target-row);
    padding: var(--md-space-8) var(--md-space-16);
    border: 1px solid var(--md-hairline);
    border-radius: var(--md-shape-large);
    background: var(--md-surface-container-lowest);
    color: var(--md-on-surface);
}
.list-row[data-compact] { padding: var(--md-space-8); }
/* A control brings its own space around its glyph; anything else keeps the ordinary row's inset. */
.list-row[data-compact] > .list-row-trailing { margin-right: calc(var(--md-space-16) - var(--md-space-8)); }
.list-row[data-compact] > .list-row-trailing:has(button) { margin-right: calc(var(--md-space-8) - var(--md-space-16)); }
.list-row:has(> .list-row-leading):not(.one-line, .wrap) {
    grid-template-columns: auto minmax(0, 1fr) auto;
}
.list-row:has(> .list-row-leading):not(.one-line, .wrap) > .list-row-leading { grid-column: 1; grid-row: 1 / span 2; }
.list-row:has(> .list-row-leading):not(.one-line, .wrap) > :is(.list-row-title, .list-row-secondary) { grid-column: 2; }
.list-row:has(> .list-row-leading):not(.one-line, .wrap) > .list-row-trailing { grid-column: 3; }
.list-row.attention {
    border-color: var(--md-primary);
    background: var(--md-primary-container);
}
@scope ([data-profile="eink"]) to ([data-profile]) {
    .list-row.attention { background: var(--md-surface-container-lowest); }
}
.list-row.filter-context {
    opacity: var(--md-context-opacity);
}
[data-theme="eink"] .list-row.attention {
    border-color: var(--md-primary);
    background: var(--md-primary-container);
}
@scope ([data-theme="eink"]) to ([data-theme]) {
    .list-row.filter-context { border-style: dashed; }
}
.list-row.wrap {
    display: flex;
    flex-wrap: wrap;
    row-gap: var(--md-space-8);
}
.list-row.wrap .list-row-title {
    flex: 1 1 auto;
    white-space: normal;
    overflow-wrap: anywhere;
}
.list-row.wrap .list-row-trailing { order: 1; max-width: 100%; }
.list-row.wrap .list-row-secondary { order: 2; flex-basis: 100%; }
.list-row.wrap .list-row-body { order: 3; flex-basis: 100%; }
.list-row.one-line {
    display: flex;
    flex-wrap: wrap;
    row-gap: var(--md-space-8);
}
.list-row.one-line .list-row-leading { flex: none; }
/* A zero basis: the title never pushes the trailing slot onto a line of its own. */
/* Size containment: a long title adds nothing to the row's min-content width,
   so a grid or panel sized by content never widens to the full title. */
.list-row.one-line .list-row-title { flex: 1 1 0; contain: inline-size; }
.list-row.one-line .list-row-trailing { order: 1; flex: 0 1 auto; min-width: 0; max-width: 50%; }
.list-row.one-line .list-row-secondary { order: 2; flex-basis: 100%; }
.list-row.one-line .list-row-body { order: 3; flex-basis: 100%; }
.list-row.selected {
    background: var(--md-primary-container);
    color: var(--md-on-primary-container);
    outline: 2px solid var(--md-hairline);
    outline-offset: calc(-1 * var(--md-space-4) / 2);
}
.list-row-leading { position: relative; z-index: var(--md-layer-raised); display: inline-flex; }
.list-row[data-pill-leading] > .list-row-leading { justify-content: center; min-width: var(--md-container-card-pill-min); }
.list-row[data-ended]:not(.selected) > .list-row-title { color: var(--md-on-surface-variant); }
.list-row[data-ended] > .list-row-title { font-style: italic; }
.list-row-title {
    grid-column: 1;
    min-width: 0;
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
    font-size: var(--md-type-title-small-size);
    line-height: var(--md-type-title-small-line-height);
    font-weight: var(--md-type-title-small-weight);
}
.list-row-title :slotted(a),
.list-row-link {
    color: inherit;
}
.list-row-link {
    text-decoration: none;
}
button.list-row-link {
    padding: 0;
    border: 0;
    background: transparent;
    color: inherit;
    font: inherit;
    text-align: left;
    cursor: pointer;
}
/* The link's hit area is the whole row. */
.list-row:not([data-direct-surface]) .list-row-link::after {
    content: "";
    position: absolute;
    inset: 0;
    border-radius: inherit;
}
.list-row-link:focus-visible {
    outline: none;
}
.list-row.linked:has(.list-row-link:focus-visible) {
    outline: var(--md-focus-ring-width) solid var(--md-primary);
    outline-offset: var(--md-focus-ring-offset);
}
.list-row-secondary {
    grid-column: 1;
    min-width: 0;
    color: var(--md-on-surface-variant);
    font-size: var(--md-type-body-small-size);
    line-height: var(--md-type-body-small-line-height);
}
.list-row.selected .list-row-secondary {
    color: inherit;
}
.list-row-body {
    grid-column: 1 / -1;
    min-width: 0;
    font-size: var(--md-type-body-small-size);
    line-height: var(--md-type-body-small-line-height);
}
/* Controls in the body and trailing slots are their own targets: positioned
   after the link in source order, they paint above its area, and hovering or
   pressing one does not light the row. Text and chips beside them stay part
   of the row's link. */
.list-row-body :deep(:is(a, button, input, select, textarea, summary, label, [tabindex])),
.list-row-trailing :deep(:is(a, button, input, select, textarea, summary, label, [tabindex], [data-status-gesture])) {
    position: relative;
}
.list-row.linked:has(:is(.list-row-body, .list-row-trailing) :is(a, button, input, select, textarea, summary, label, [tabindex]):is(:hover, :focus-visible))::before {
    opacity: 0;
}
.list-row-trailing {
    grid-column: 2;
    grid-row: 1 / span 2;
    display: inline-flex;
    align-items: center;
    gap: var(--md-space-8);
}
</style>
