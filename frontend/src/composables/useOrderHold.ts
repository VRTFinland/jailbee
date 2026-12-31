import {onBeforeUnmount, readonly, ref, watch, type Ref} from 'vue'
import {GRID_STOP} from '../dashboardKeyboard'

/** How long after its last reason a hold lasts: crossing the gap between two cards, or a menu giving focus back, does not end it. */
export const HOLD_RELEASE_MS = 300
const OPEN_MENU = `:is(${GRID_STOP}) [aria-haspopup][aria-expanded="true"]`

/**
 * Whether the user is on the grid, so that an automatic order must wait: the
 * pointer rests on a card, a card's menu is open or the keyboard is on
 * it. Focus a mouse left behind is no reason: nothing would ever end it. The caller
 * consults it before it applies an order; readings and membership never wait.
 */
export function useOrderHold(grid: Readonly<Ref<HTMLElement | undefined>>): Readonly<Ref<boolean>> {
    const held = ref(false)
    /** The card under the pointer. One that has left the page holds nothing. */
    let hovered: Element | null = null
    let release: ReturnType<typeof setTimeout> | undefined

    function reason(): boolean {
        const focused = document.activeElement
        return !!hovered?.isConnected || !!grid.value && (grid.value.contains(focused) && focused!.matches(':focus-visible') || !!grid.value.querySelector(OPEN_MENU))
    }
    function evaluate() {
        if (reason()) {
            clearTimeout(release)
            release = undefined
            held.value = true
        } else if (held.value && release === undefined) {
            release = setTimeout(() => { release = undefined; held.value = reason() }, HOLD_RELEASE_MS)
        }
    }
    function pointer(event: PointerEvent) {
        const at = event.type === 'pointerover' ? event.target : event.relatedTarget
        hovered = at instanceof Element && grid.value?.contains(at) ? at.closest('[data-container]') : null
        evaluate()
    }

    watch(grid, (element, _previous, onCleanup) => {
        evaluate()
        if (!element) { hovered = null; return }
        // Opened and closed menus, and removed cards, which leave without an event.
        const observer = new MutationObserver(evaluate)
        observer.observe(element, {subtree: true, childList: true, attributeFilter: ['aria-expanded']})
        for (const type of ['pointerover', 'pointerout'] as const) element.addEventListener(type, pointer)
        for (const type of ['focusin', 'focusout'] as const) element.addEventListener(type, evaluate)
        onCleanup(() => {
            observer.disconnect()
            for (const type of ['pointerover', 'pointerout'] as const) element.removeEventListener(type, pointer)
            for (const type of ['focusin', 'focusout'] as const) element.removeEventListener(type, evaluate)
        })
    }, {flush: 'post', immediate: true})
    onBeforeUnmount(() => clearTimeout(release))
    return readonly(held)
}
