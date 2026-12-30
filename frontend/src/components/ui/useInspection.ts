import {inject, onBeforeUnmount, ref, watch, type Ref} from "vue"
import {routeLocationKey} from "vue-router"

export const HINT_DELAY = 350
export const PREVIEW_DELAY = 650
const PRESS_DELAY = 500
/** Movement, in CSS px, that turns a press into a drag or a pan. */
const PRESS_SLOP = 10
/** How long after a release the browser may still synthesise its click. */
const CLICK_MS = 700
/** The browser scrolls a newly focused target into view just after the focus event. */
const FOCUS_SCROLL_MS = 150
const OVERLAYS = '[role="menu"], [role="listbox"], [role="dialog"], [role="alertdialog"], dialog'
/** Announces an opening, so at most one inspection is ever visible. */
const OPENED = "ui-inspection-opened"

type Source = "hover" | "focus" | "touch"
interface Press {id: number; x: number; y: number; touch: boolean; swallow: boolean; end: () => void}

/**
 * When to inspect a target: delayed mouse hover, keyboard focus, or a touch
 * long press, which then swallows its own click. Presentation stays with the
 * caller; `delay` is read when the pointer enters.
 */
export function useInspection(element: Ref<HTMLElement | undefined>, delay: () => number) {
    const open = ref(false)
    let source: Source | undefined
    let timer: ReturnType<typeof setTimeout> | undefined
    let armedAt = 0
    let place = {x: 0, y: 0}
    let press: Press | undefined
    /** Focus went into an overlay this target opened; its return is not a new inspection. */
    let returning = false
    let unwatch: (() => void) | undefined

    const expanded = () => element.value?.getAttribute("aria-expanded") === "true"
    const outside = (node: EventTarget | null) => !(node instanceof Node && element.value?.contains(node))
    function rect() {
        const {x = 0, y = 0} = element.value?.getBoundingClientRect() ?? {}
        return {x, y}
    }

    function cancel() {
        clearTimeout(timer)
        unwatch?.()
        unwatch = source = undefined
        open.value = false
    }
    function arm(by: Source, ms: number) {
        cancel()
        source = by
        armedAt = Date.now()
        place = rect()
        unwatch = watchForCancel()
        if (ms) timer = setTimeout(show, ms)
        else show()
    }
    function show() {
        // The rest of a held press, including its click, belongs to the inspection.
        if (source === "touch" && press) press.swallow = true
        document.dispatchEvent(new CustomEvent(OPENED, {detail: element.value}))
        open.value = true
    }

    function watchForCancel() {
        const scroll = () => {
            const now = rect()
            if (Math.abs(now.x - place.x) < 1 && Math.abs(now.y - place.y) < 1) return
            if (source === "focus" && Date.now() - armedAt < FOCUS_SCROLL_MS) place = now
            else cancel()
        }
        const escape = (event: KeyboardEvent) => {
            if (event.key !== "Escape") return
            // From a focused control Escape also belongs to its card or menu. A key pressed in an
            // overlay is that overlay's own, even where its content moved under a resting pointer.
            const owned = event.target instanceof Element && event.target.closest(OVERLAYS)
            if (open.value && source !== "focus" && !owned) { event.preventDefault(); event.stopPropagation() }
            cancel()
        }
        const down = (event: Event) => { if (outside(event.target)) cancel() }
        const opened = (event: Event) => { if ((event as CustomEvent).detail !== element.value) cancel() }
        const observer = new MutationObserver(records => {
            const added = records.flatMap(record => [...record.addedNodes])
            if (added.some(node => node instanceof Element && outside(node)
                && (node.matches(OVERLAYS) || node.querySelector(OVERLAYS)))) cancel()
        })
        observer.observe(document.body, {childList: true, subtree: true})
        window.addEventListener("scroll", scroll, true)
        window.addEventListener("blur", cancel)
        document.addEventListener("keydown", escape, true)
        document.addEventListener("pointerdown", down, true)
        document.addEventListener(OPENED, opened)
        return () => {
            observer.disconnect()
            window.removeEventListener("scroll", scroll, true)
            window.removeEventListener("blur", cancel)
            document.removeEventListener("keydown", escape, true)
            document.removeEventListener("pointerdown", down, true)
            document.removeEventListener(OPENED, opened)
        }
    }

    /**
     * Follow one press at document level until its click has passed. It outlives
     * the target: when a live update removes a pressed target, the click must
     * not land on whatever took its place.
     */
    function beginPress(event: PointerEvent) {
        press?.end()
        const pressed = element.value!
        let expiry: ReturnType<typeof setTimeout> | undefined
        const move = (moved: PointerEvent) => {
            if (moved.pointerId !== current.id || Math.hypot(moved.clientX - current.x, moved.clientY - current.y) <= PRESS_SLOP) return
            current.swallow = true
            cancel()
        }
        const release = (released: PointerEvent) => {
            if (released.pointerId !== current.id) return
            document.removeEventListener("pointermove", move, true)
            if (source === "touch" && !open.value) cancel()
            clearTimeout(expiry)
            expiry = setTimeout(end, CLICK_MS)
        }
        const click = (clicked: MouseEvent) => {
            const own = !pressed.isConnected || pressed.contains(clicked.target as Node)
            if (own && (current.swallow || !pressed.isConnected)) {
                clicked.preventDefault()
                clicked.stopImmediatePropagation()
            }
            end()
        }
        const end = () => {
            clearTimeout(expiry)
            document.removeEventListener("pointermove", move, true)
            document.removeEventListener("pointerup", release, true)
            document.removeEventListener("pointercancel", release, true)
            document.removeEventListener("click", click, true)
            document.removeEventListener("pointerdown", end, true)
            if (press === current) press = undefined
        }
        const current: Press = {id: event.pointerId, x: event.clientX, y: event.clientY,
            touch: event.pointerType === "touch", swallow: false, end}
        document.addEventListener("pointermove", move, true)
        document.addEventListener("pointerup", release, true)
        document.addEventListener("pointercancel", release, true)
        document.addEventListener("click", click, true)
        // A new press starts clean. This one has already passed the document.
        document.addEventListener("pointerdown", end, true)
        press = current
    }

    const listeners = {
        onPointerenter(event: PointerEvent) {
            if (event.pointerType === "touch" || event.buttons || expanded()) return
            returning = false
            if (!open.value) arm("hover", delay())
        },
        onPointerleave(event: PointerEvent) {
            if (event.pointerType !== "touch" && source === "hover") cancel()
        },
        onPointerdown(event: PointerEvent) {
            cancel()
            if (event.button !== 0) return
            beginPress(event)
            if (event.pointerType === "touch") arm("touch", PRESS_DELAY)
        },
        onContextmenu(event: MouseEvent) {
            // The platform's own long-press menu must not replace the inspection.
            if (!press?.touch) return
            event.preventDefault()
            event.stopPropagation()
        },
        onFocus() {
            const returned = returning
            returning = false
            if (returned || press || expanded() || !element.value?.matches(":focus-visible")) return
            arm("focus", 0)
        },
        onBlur(event: FocusEvent) {
            const overlay = event.relatedTarget instanceof Element ? event.relatedTarget.closest(OVERLAYS) : null
            returning = overlay !== null && !overlay.contains(element.value ?? null)
            cancel()
        },
    }

    // Absent in a standalone mount without a router.
    const route = inject(routeLocationKey, undefined)
    if (route) watch(() => route.fullPath, cancel)
    onBeforeUnmount(cancel)
    return {open, cancel, listeners}
}
