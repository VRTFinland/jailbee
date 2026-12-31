<script setup lang="ts">
import "./state-layer.css"
import "./overlays.css"
import {computed, nextTick, onBeforeUnmount, ref, useId, watch} from "vue"
import {DialogRoot, DialogTrigger, DialogPortal, DialogOverlay, DialogContent, DialogTitle, DialogDescription, DialogClose} from "reka-ui"
import IconButton from "./IconButton.vue"
import {useOverlayScope} from "./overlayScope"
import {viewportBounds, viewportListeners} from "./viewportPlacement"

defineOptions({inheritAttrs: false})
const props = withDefaults(defineProps<{
    title: string
    description?: string
    placement?: "dialog" | "drawer" | "sheet" | "popover"
    /** The invoking control for a popover opened from another menu. */
    popoverAnchor?: HTMLElement
    /** Where focus returns when that is not the anchor: the element a shortcut was pressed on. */
    returnFocus?: HTMLElement
    closeLabel?: string
    /** Live readers keep following the document while preferences are open. */
    preserveScroll?: boolean
    /** Paginated forms account for their own header and dismissal control. */
    hideHeader?: boolean
    /** A normal-size drawer is a non-modal panel between the title bar and `--dock-bottom`, so the page stays usable. */
    docked?: boolean
    /** A drawer without top padding, for content that brings its own sticky header. */
    flush?: boolean
    maximizable?: boolean
    /** Keep the resizable layout while the maximize action is temporarily unavailable. */
    hideMaximize?: boolean
    minimizable?: boolean
    /** A wide dialog of fixed height (a full-height sheet on a phone): the body fills it and the footer stays put. */
    fixed?: boolean
}>(), {placement: "dialog", description: undefined, closeLabel: "Close dialog", preserveScroll: false, hideHeader: false, docked: false, flush: false, maximizable: false, minimizable: false, fixed: false})
const emit = defineEmits<{positioned: []}>()
const open = defineModel<boolean>("open", {default: false})
const size = defineModel<"normal" | "maximized" | "minimized">("size", {default: "normal"})
const sizable = computed(() => props.placement === "drawer" || props.placement === "sheet" || (props.placement === "dialog" && props.maximizable))
const effectiveSize = computed(() => sizable.value && !(props.placement === "dialog" && size.value === "minimized") ? size.value : "normal")
const minimized = computed(() => effectiveSize.value === "minimized")
const modalOpen = computed({get: () => open.value && !minimized.value, set: value => { open.value = value }})
const restoredSize = ref<"normal" | "maximized">("normal")
const minimizedBar = ref<HTMLElement>()
// Minimizing keeps the kind of content it hides, so restoring never remounts it (scroll position survives).
const dockable = computed(() => props.docked && props.placement === "drawer")
const nonModal = computed(() => dockable.value && (minimized.value ? restoredSize.value : effectiveSize.value) === "normal")
// Reka swaps (and remounts) its content component when `modal` changes, so a dockable drawer
// stays non-modal to Reka for its whole life and is made modal here when maximized with a scrim
// and aria-modal (Reka's focus scope loops Tab in either kind). Maximize/restore then keep the
// slot mounted, so scroll position, reader mode and focus survive.
const ownModal = computed(() => dockable.value && !nonModal.value && !minimized.value)
const barTitleId = useId()
watch(effectiveSize, (value, previous) => {
    if (value === "minimized" && previous !== "minimized") restoredSize.value = previous
})
async function focusMinimizedBar() {
    // Presence releases the modal's focus scope after its leave event.
    await nextTick()
    await nextTick()
    if (minimized.value) minimizedBar.value?.querySelector("button")?.focus({preventScroll: true})
}
const anchor = ref<HTMLElement>()
const scope = useOverlayScope(anchor, open)
const position = ref<Record<string, string>>()
const anchored = computed(() => props.placement === "popover")
function restorePopoverFocus(event: Event) {
    const origin = props.returnFocus?.isConnected ? props.returnFocus : props.popoverAnchor
    if (!anchored.value || !origin?.isConnected) return
    event.preventDefault()
    // A key pressed while the popover was closing may have moved focus already.
    const focused = document.activeElement
    if (focused && focused !== document.body && !(event.target as Element | null)?.contains(focused)) return
    origin.focus({preventScroll: true})
}
function place() {
    if (!anchored.value || !anchor.value) return
    const trigger = (props.popoverAnchor ?? anchor.value.querySelector("button"))?.getBoundingClientRect()
    if (!trigger) return
    const v = viewportBounds()
    const gap = 4 * v.scale
    // 22rem, as in the stylesheet; rem follows the body text size setting.
    const rem = parseFloat(getComputedStyle(document.documentElement).fontSize) || 16
    const width = Math.min(22 * rem * v.scale, v.right - v.left - 2 * gap)
    const left = Math.max(v.left + gap, Math.min(trigger.right - width, v.right - gap - width))
    const top = Math.max(v.top + gap, Math.min(trigger.bottom + gap, v.bottom - gap))
    position.value = {
        left: `${left / v.scale}px`, top: `${top / v.scale}px`,
        width: `${width / v.scale}px`, maxHeight: `${(v.bottom - gap - top) / v.scale}px`,
    }
    void nextTick(() => emit("positioned"))
}
watch(open, async value => {
    if (value) {
        await nextTick()
        place()
        viewportListeners(place, true)
    } else viewportListeners(place, false)
})
onBeforeUnmount(() => viewportListeners(place, false))
</script>

<template>
    <span ref="anchor">
        <!-- Keep the modal body mounted while its non-modal edge bar is shown. -->
        <DialogRoot v-model:open="modalOpen" :modal="!dockable" :unmount-on-hide="false">
            <DialogTrigger v-if="$slots.trigger" as-child><slot name="trigger" /></DialogTrigger>
            <DialogPortal v-if="open">
                <div v-bind="scope" class="ui-overlay-scope" :data-dialog-placement="placement">
                    <div v-if="(preserveScroll || ownModal) && !minimized && !nonModal" class="ui-dialog-scrim" @pointerdown.left.self.prevent />
                    <DialogOverlay v-else-if="!minimized && !nonModal" class="ui-dialog-scrim" />
                    <div v-if="minimized" ref="minimizedBar" class="ui-dialog ui-dialog-minimized ui-focus-ring" role="dialog"
                        :aria-labelledby="barTitleId" :data-placement="placement" data-size="minimized"
                        @keydown.esc.stop="open = false">
                        <h2 :id="barTitleId" class="ui-dialog-title">{{ title }}</h2>
                        <div class="ui-dialog-controls">
                            <IconButton icon="expand-content" label="Restore dialog" @click="size = restoredSize" />
                            <IconButton icon="close" :label="closeLabel" @click="open = false" />
                        </div>
                    </div>
                    <DialogContent class="ui-dialog ui-focus-ring" :class="{'ui-popup': anchored}" :data-placement="placement" :data-size="effectiveSize" :data-docked="nonModal || undefined" :data-flush="flush || undefined" :data-fixed="fixed || undefined" :data-maximizable="maximizable || undefined" :style="position"
                        v-bind="{...$attrs, 'aria-modal': minimized || nonModal ? undefined : 'true', ...(!description && {'aria-describedby': undefined})}"
                        @interact-outside="nonModal && $event.preventDefault()"
                        @close-auto-focus="restorePopoverFocus" @after-leave="focusMinimizedBar">
                        <header class="ui-dialog-header" :class="{'ui-dialog-hidden-header': hideHeader}">
                            <slot name="leading" />
                            <DialogTitle class="ui-dialog-title"><slot name="title">{{ title }}</slot></DialogTitle>
                            <div v-if="!hideHeader" class="ui-dialog-controls">
                                <IconButton v-if="sizable && placement !== 'dialog' && minimizable" icon="remove" label="Minimize dialog" @click="size = 'minimized'" />
                                <IconButton v-if="sizable && maximizable && !hideMaximize" class="ui-dialog-maximize" :icon="effectiveSize === 'maximized' ? 'collapse-content' : 'expand-content'"
                                    :label="effectiveSize === 'maximized' ? 'Restore dialog size' : 'Maximize dialog'"
                                    @click="size = effectiveSize === 'maximized' ? 'normal' : 'maximized'" />
                                <slot name="controls" />
                                <DialogClose as-child><IconButton icon="close" :label="closeLabel" /></DialogClose>
                            </div>
                        </header>
                        <DialogDescription v-if="description" class="ui-dialog-description">{{ description }}</DialogDescription>
                        <slot :close="() => open = false" />
                        <footer v-if="$slots.actions" class="ui-dialog-actions">
                            <slot name="actions" :close="() => open = false" />
                        </footer>
                    </DialogContent>
                </div>
            </DialogPortal>
        </DialogRoot>
    </span>
</template>

<style scoped>
.ui-dialog-scrim {
    pointer-events: auto;
    position: fixed;
    inset: 0;
    z-index: var(--md-layer-scrim);
    background: var(--md-scrim);
}
.ui-dialog {
    position: fixed;
    z-index: var(--md-layer-dialog);
    inset: auto 0 0;
    max-height: 90dvh;
    overflow: auto;
    padding: var(--md-space-24);
    border: 1px solid var(--md-hairline);
    border-radius: var(--md-shape-extra-large) var(--md-shape-extra-large) 0 0;
    background: var(--md-surface-container-high);
    color: var(--md-on-surface);
    font-family: var(--md-font-body);
    font-size: var(--md-type-body-large-size);
    line-height: var(--md-type-body-large-line-height);
    animation: ui-overlay-appear var(--md-motion-duration) var(--md-motion-easing);
}
.ui-dialog[data-placement="popover"] {
    inset: auto;
    box-sizing: border-box;
    overflow-y: auto;
    min-width: 0;
    max-width: none;
    width: min(22rem, calc(100vw - var(--md-space-32)));
    max-height: none;
    padding: var(--md-space-8);
    border-radius: var(--md-shape-extra-small);
    background: var(--md-surface-container);
    font-size: var(--md-type-body-medium-size);
    line-height: var(--md-type-body-medium-line-height);
}
.ui-dialog[data-placement="popover"].ui-submenus:has(> .ui-submenu-flyout) { overflow: visible; }
.ui-dialog-hidden-header {
    position: absolute;
    width: 1px;
    height: 1px;
    overflow: hidden;
    clip-path: inset(50%);
}
.ui-dialog-header {
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: var(--md-space-16);
}
.ui-dialog-title {
    min-width: 0;
    margin: 0;
    font-size: var(--md-type-title-large-size);
    line-height: var(--md-type-title-large-line-height);
    font-weight: var(--md-type-title-large-weight);
}
.ui-dialog-description {
    margin: var(--md-space-8) 0 var(--md-space-16);
    color: var(--md-on-surface-variant);
}
.ui-dialog-actions {
    display: flex;
    flex-wrap: wrap;
    justify-content: flex-end;
    gap: var(--md-space-8);
    margin-top: var(--md-space-16);
}
/* Fixed: a full-height sheet on a phone; the body slot grows, the header and footer keep their size. */
.ui-dialog[data-fixed] {
    box-sizing: border-box;
    inset: 0;
    height: auto;
    max-height: none;
    display: flex;
    flex-direction: column;
    overflow: hidden;
    border-radius: var(--md-shape-none);
}
:where(.ui-dialog[data-fixed]) > * { flex: none; }
.ui-dialog[data-fixed] > .ui-dialog-header { margin-bottom: var(--md-space-12); }
.ui-dialog[data-placement="drawer"], .ui-dialog[data-placement="sheet"] {
    border-radius: var(--md-shape-large) var(--md-shape-large) 0 0;
    animation: ui-sheet-up var(--md-motion-sheet-duration) var(--md-motion-easing);
}
[data-dialog-placement="drawer"] .ui-dialog-scrim, [data-dialog-placement="sheet"] .ui-dialog-scrim {
    animation: ui-overlay-appear var(--md-motion-sheet-duration) var(--md-motion-easing);
}
.ui-dialog-controls {
    display: flex;
    align-items: center;
    gap: var(--md-space-4);
    flex: none;
}
.ui-dialog[data-placement="drawer"] .ui-dialog-header,
.ui-dialog[data-placement="sheet"] .ui-dialog-header {
    position: sticky;
    top: 0;
    z-index: var(--md-layer-raised);
    margin-bottom: var(--md-space-16);
    padding: var(--md-space-8) 0;
    background: var(--md-surface-container-high);
}
/* A sticky box stops at the scroller's content edge, below its padding, so the
   header carries the top padding itself and pins at the dialog's own top edge;
   otherwise scrolled rows show in the padding band above it. */
.ui-dialog[data-placement="drawer"]:not([data-flush], .ui-dialog-minimized),
.ui-dialog[data-placement="sheet"]:not([data-flush], .ui-dialog-minimized) { padding-top: 0; }
.ui-dialog[data-placement="drawer"]:not([data-flush], .ui-dialog-minimized) .ui-dialog-header,
.ui-dialog[data-placement="sheet"]:not([data-flush], .ui-dialog-minimized) .ui-dialog-header { padding-top: var(--md-space-32); }
.ui-dialog[data-flush]:is([data-placement="drawer"], [data-placement="sheet"]) { padding-top: 0; }
.ui-dialog[data-flush]:is([data-placement="drawer"], [data-placement="sheet"]) .ui-dialog-header { margin-bottom: 0; padding: 0; }
.ui-dialog[data-size="maximized"] {
    box-sizing: border-box;
    inset: 0;
    width: 100%;
    height: auto;
    max-height: none;
    border-radius: var(--md-shape-none);
}
.ui-dialog[data-placement="dialog"][data-maximizable]:not([data-fixed]) { padding-top: 0; }
.ui-dialog[data-placement="dialog"][data-maximizable]:not([data-fixed]) .ui-dialog-header:not(.ui-dialog-hidden-header) {
    position: sticky;
    top: 0;
    z-index: var(--md-layer-raised);
    padding: var(--md-space-24) 0 var(--md-space-8);
    background: var(--md-surface-container-high);
}
.ui-dialog-minimized {
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: var(--md-space-8);
    padding: var(--md-space-4) var(--md-space-12);
    box-sizing: border-box;
    animation: none;
}
.ui-dialog-minimized .ui-dialog-title {
    min-width: 0;
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
    font-size: var(--md-type-title-small-size);
    line-height: var(--md-type-title-small-line-height);
}
@keyframes ui-sheet-up { from { transform: translateY(100%); } to { transform: translateY(0); } }
@keyframes ui-sheet-in { from { transform: translateX(100%); } to { transform: translateX(0); } }
@media (max-width: 47.999rem) {
    .ui-dialog[data-placement="dialog"][data-maximizable]:not([data-fixed]) {
        inset: 0;
        max-height: none;
        border-radius: var(--md-shape-none);
    }
    .ui-dialog[data-placement="dialog"]:not([data-fixed]) .ui-dialog-maximize,
    .ui-dialog[data-placement="dialog"][data-command-surface] .ui-dialog-maximize { display: none; }
    .ui-dialog[data-placement="drawer"], .ui-dialog[data-placement="sheet"] {
        bottom: var(--safe-area-bottom);
    }
}
@media (min-width: 48rem) {
    .ui-dialog[data-placement="dialog"] {
        inset: 0;
        margin: auto;
        height: fit-content;
        width: min(32rem, 90vw);
        border-radius: var(--md-shape-extra-large);
    }
    .ui-dialog[data-placement="dialog"][data-fixed] {
        inset: 0;
        margin: auto;
        width: min(52rem, 92vw);
        height: min(40rem, 85dvh);
        border-radius: var(--md-shape-extra-large);
    }
    .ui-dialog[data-placement="dialog"][data-size="maximized"] {
        width: 100%;
        height: 100dvh;
        max-height: none;
        border-radius: var(--md-shape-none);
    }
    .ui-dialog[data-placement="dialog"][data-size="maximized"]:not([data-fixed]) {
        inset: var(--md-space-16);
        width: auto;
        height: auto;
        border-radius: var(--md-shape-medium);
    }
    .ui-dialog[data-placement="drawer"] {
        inset: 0 0 max(var(--dock-bottom), var(--safe-area-bottom)) auto;
        width: min(var(--md-layout-drawer-width), 90vw);
        max-height: none;
        border-left: 1px solid var(--md-outline-variant);
        border-radius: var(--md-shape-medium) 0 0 var(--md-shape-medium);
        box-shadow: var(--md-elevation-level-2);
        animation-name: ui-sheet-in;
    }
    .ui-dialog[data-placement="drawer"][data-docked] {
        inset: calc(var(--app-banner-height) + var(--title-bar-height)) 0 max(var(--dock-bottom), var(--safe-area-bottom)) auto;
        max-height: none;
    }
    .ui-dialog[data-placement="drawer"][data-size="maximized"] {
        inset: calc(var(--app-banner-height) + var(--title-bar-height)) 0 var(--safe-area-bottom);
        width: 100%;
        height: auto;
        max-height: none;
        border-radius: var(--md-shape-none);
    }
    .ui-dialog-minimized[data-placement="drawer"] {
        inset: var(--title-bar-height) 0 auto auto;
        width: auto;
        max-width: calc(var(--md-target-min) * 2 + var(--md-space-32));
        flex-direction: column;
        padding: var(--md-space-8) var(--md-space-4);
        animation: none;
    }
    .ui-dialog-minimized[data-placement="drawer"] .ui-dialog-title {
        writing-mode: vertical-rl;
        max-height: 40dvh;
    }
    .ui-dialog-minimized[data-placement="drawer"] .ui-dialog-controls {
        flex-direction: column;
    }
    [data-theme="eink"] .ui-dialog[data-placement="drawer"] {
        border-left-color: var(--md-hairline);
        box-shadow: none;
    }
    [data-profile="eink"] .ui-dialog[data-placement="drawer"] {
        border-left-color: var(--md-on-surface);
        box-shadow: none;
    }
}
</style>
