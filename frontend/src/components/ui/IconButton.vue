<script setup lang="ts">
// A round icon-only button (#167) with the 44px hit area. The label is
// required: it names the button for assistive technology and as a tooltip.
// The default slot holds decorations drawn over the icon (MenuButton's dot).
import Icon from "./Icon.vue"
import Spinner from "./Spinner.vue"
import type {IconName} from "./material-symbols/paths"

withDefaults(defineProps<{
    icon: IconName
    label: string
    /** Compact reader chrome; the hit area still extends to 44px above it. */
    compact?: boolean
    /** Compact inline table header on fine pointers; full target on touch. */
    inlineHeader?: boolean
    /** Larger target for reader actions; phone-row applies only below 600px. */
    target?: "min" | "row" | "phone-row"
    disabled?: boolean
    busy?: boolean
    inheritSpinnerColor?: boolean
    variant?: "text" | "tonal" | "danger" | "error" | "attention"
}>(), {compact: false, disabled: false, variant: "text"})
defineEmits<{click: [event: MouseEvent]}>()
</script>

<template>
    <button type="button" class="icon-button ui-state-layer ui-focus-ring" :aria-label="label" :title="label"
        :data-variant="variant" :data-target="target" :data-compact="compact || undefined" :data-inline-header="inlineHeader || undefined" :disabled="disabled" @click="$emit('click', $event)">
        <Spinner v-if="busy" :inherit-color="inheritSpinnerColor" />
        <Icon v-else :name="icon" :size="inlineHeader ? 'small' : undefined" />
        <slot />
    </button>
</template>

<style src="./state-layer.css"></style>

<style scoped>
.icon-button {
    display: inline-grid;
    place-items: center;
    flex: none;
    width: var(--md-target-min);
    height: var(--md-target-min);
    padding: 0;
    border: 0;
    border-radius: var(--md-shape-full);
    background: transparent;
    color: var(--md-on-surface-variant);
    cursor: pointer;
    box-shadow: none;
}
.icon-button[data-target="row"] {
    width: var(--md-target-row);
    height: var(--md-target-row);
}
@media (width < 600px) {
    .icon-button[data-target="phone-row"] {
        width: var(--md-target-row);
        height: var(--md-target-row);
    }
}
.icon-button[data-variant="danger"] { color: var(--md-error); }
.icon-button[data-variant="error"] { background: var(--md-error-container); color: var(--md-on-error-container); }
.icon-button[data-variant="tonal"] {
    border: 1px solid var(--md-hairline);
    background: var(--md-primary-container);
    color: var(--md-on-primary-container);
}
.icon-button[data-variant="attention"] {
    border: 1px solid var(--md-on-surface);
    background: var(--md-primary);
    color: var(--md-on-primary);
}
[data-theme="eink"] .icon-button[data-variant="attention"],
[data-profile="eink"] .icon-button[data-variant="attention"] {
    background: var(--md-on-surface);
    color: var(--md-surface);
}
/* The full target extends upwards from the visible control. */
.icon-button[data-compact] {
    min-width: var(--md-target-min);
    height: var(--md-space-24);
    overflow: visible;
}
.icon-button[data-compact]::after {
    content: "";
    position: absolute;
    bottom: 0;
    left: 0;
    width: 100%;
    height: var(--md-target-min);
}
@media (hover: hover) and (pointer: fine) {
    .icon-button[data-inline-header] {
        width: var(--md-target-inline-header);
        height: var(--md-target-inline-header);
    }
}
.icon-button:disabled {
    cursor: default;
    color: color-mix(in srgb, var(--md-on-surface) calc(var(--md-disabled-content-opacity) * 100%), transparent);
}
[data-theme="eink"] .icon-button:disabled,
[data-profile="eink"] .icon-button:disabled {
    border: 1px dashed var(--md-indicator-load-ok);
    background: var(--md-indicator-surface);
    color: var(--md-indicator-load-ok);
    font-weight: normal;
}
</style>
