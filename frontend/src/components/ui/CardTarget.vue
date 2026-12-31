<script setup lang="ts">
import {computed, inject, ref, useId} from "vue"
import {RouterLink, type RouteLocationRaw} from "vue-router"
import Tooltip from "./Tooltip.vue"
import {CARD_TARGETS_TABBABLE} from "./cardTargetFocus"
import {HINT_DELAY, PREVIEW_DELAY, useInspection} from "./useInspection"

/**
 * One cell of a card: a single native link or button that fills its allocated
 * cell, explains itself on inspection and runs exactly one thing. Its content
 * must not contain links or controls. Attributes and listeners fall through to
 * the element, so it also works as a `Menu` or `Dialog` trigger.
 */
const props = defineProps<{
    /** The exact accessible name, also the heading of the hint. */
    label: string
    /** The rest of the hint (line breaks are kept) and the accessible description. */
    hint?: string
    /** The accessible description when it must say more than the hint shows. */
    description?: string
    /** At most one destination: a route, a URL or an action. Without one the target can only be inspected. */
    to?: RouteLocationRaw
    href?: string
    action?: boolean
    /** Refuses activation but stays inspectable; say why in `hint`. */
    disabled?: boolean
    /** The content is a reading, not a control's name: it stays at full strength while disabled. */
    reading?: boolean
    /** Marks a text target, such as the card's name, with an underline instead of a filled cell. */
    underline?: boolean
}>()
const emit = defineEmits<{activate: [event: MouseEvent]}>()
const slots = defineSlots<{default?(): unknown; preview?(): unknown}>()

const element = ref<HTMLElement>()
function setElement(value: unknown) {
    element.value = value instanceof HTMLElement ? value : (value as {$el?: HTMLElement} | null)?.$el ?? undefined
}
const id = useId()
const {open, cancel, listeners} = useInspection(element, () => slots.preview ? PREVIEW_DELAY : HINT_DELAY)

const interactive = computed(() => props.to !== undefined || props.href !== undefined || props.action)
const enabled = computed(() => interactive.value && !props.disabled)
const tag = computed(() => !interactive.value ? "span" : props.disabled || props.action ? "button" : props.to !== undefined ? RouterLink : "a")
const tabbable = inject(CARD_TARGETS_TABBABLE, undefined)
const own = computed(() => !interactive.value ? {role: "img", tabindex: 0}
    : props.disabled ? {type: "button", "aria-disabled": "true"}
    : props.action ? {type: "button"} : props.to !== undefined ? {to: props.to} : {href: props.href})
const semantics = computed(() => tabbable?.value === false ? {...own.value, tabindex: -1} : own.value)

function refuse(event: Event) {
    if (!interactive.value || !props.disabled) return
    // Escape, Tab and the grid's own keys still work on a disabled target.
    if (event instanceof KeyboardEvent && !["Enter", " "].includes(event.key)
        && !(event.key === "ArrowDown" && element.value?.hasAttribute("aria-haspopup"))) return
    event.preventDefault()
    event.stopImmediatePropagation()
}
function activate(event: MouseEvent) {
    if (!enabled.value) return
    cancel()
    emit("activate", event)
}
</script>

<template>
    <component :is="tag" :ref="setElement" v-bind="{...semantics, ...listeners}" class="card-target" :class="{underline}"
        data-card-target :data-interactive="enabled || undefined" :data-reading="reading || undefined" :aria-label="label" :aria-description="description || hint || undefined"
        :aria-describedby="open && (hint || $slots.preview) ? id : undefined"
        @click.capture="refuse" @keydown.capture="refuse" @click="activate">
        <slot />
        <Tooltip :id="id" :open="open" :trigger="element" passive-escape>
            <div class="card-target-hint">
                <strong aria-hidden="true">{{ label }}</strong>
                <slot v-if="$slots.preview" name="preview" />
                <span v-else-if="hint">{{ hint }}</span>
            </div>
        </Tooltip>
    </component>
</template>

<style src="./card-target.css"></style>
