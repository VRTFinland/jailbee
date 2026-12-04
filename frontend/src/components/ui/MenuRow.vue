<script setup lang="ts">
import {RouterLink, type RouteLocationRaw} from "vue-router"
import Icon from "./Icon.vue"
import "./state-layer.css"
import "./overlays.css"
import type {IconName} from "./material-symbols/paths"
withDefaults(defineProps<{
    action?: boolean
    to?: RouteLocationRaw
    as?: "div" | "label"
    selected?: boolean
    current?: boolean
    sectionStart?: boolean
    /** A leading decorative icon, as in `Menu` rows. */
    icon?: IconName
    /** A section heading inside a flat menu: quiet label type, not an action. */
    heading?: boolean
    /** Dropdown groups own their accessible label, not a document heading. */
    headingSemantics?: boolean
}>(), {action: false, as: "div", selected: undefined, sectionStart: false, heading: false, headingSemantics: true})
defineEmits<{click: [event: MouseEvent]}>()
</script>

<template>
    <component :is="to ? RouterLink : action ? 'button' : as" :to="to" class="ui-menu-row ui-option" :class="{'ui-state-layer ui-focus-ring': action || to, 'ui-menu-row-heading': heading}"
        :role="heading && headingSemantics ? 'heading' : undefined" :aria-level="heading && headingSemantics ? 2 : undefined"
        :type="action ? 'button' : undefined" :aria-pressed="selected" :aria-current="current || undefined" :data-state="selected || current ? 'checked' : undefined"
        :data-section-start="sectionStart || undefined" @click="$emit('click', $event)"><Icon v-if="icon" :name="icon" size="small" /><slot /></component>
</template>

<style scoped>
.ui-menu-row {
    width: 100%;
    margin: 0;
    justify-content: flex-start;
    background: transparent;
    color: var(--md-on-surface);
    border: 1px solid transparent;
    font: inherit;
    text-align: start;
    cursor: default;
}
button.ui-menu-row, a.ui-menu-row { cursor: pointer; text-decoration: none; }
.ui-menu-row[data-state="checked"] { background: var(--md-primary-container); color: var(--md-on-primary-container); border-color: var(--md-hairline); }
.ui-menu-row-heading { color: var(--md-on-surface-variant); font-size: var(--md-type-label-small-size); font-weight: var(--md-type-label-small-weight); }
.ui-menu-row[data-section-start] { border-top-color: var(--md-outline-variant); padding-top: var(--md-space-16); }
</style>
