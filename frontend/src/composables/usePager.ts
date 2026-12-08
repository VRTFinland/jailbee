// Page turns for the e-ink profile: the document is cut into viewport-sized
// pages and moved a page at a time, jumping (never smooth-scrolling) so the
// screen repaints once per turn. The safe area or composer bounds the
// readable area; a view with a sticky header reserves that too.
import {computed, onBeforeUnmount, onMounted, onUpdated, ref, watch, type ComputedRef, type Ref} from "vue"

import {settings} from "../settings"
import {rootZoom} from "./rootZoom"
import {readableBottom} from "./readableBottom"

interface PagerBounds {
    left: number
    right: number
    top: number
    bottom: number
    scrollbarWidth: number
}

export interface Pager {
    /** Zero-based current page. */
    page: Ref<number>
    pageCount: ComputedRef<number>
    /** Fixed viewport positions matching the backward and forward page steps. */
    guideTops: ComputedRef<number[]>
    bounds: Ref<PagerBounds | null>
    next(): void
    prev(): void
    /** Jump to the last page that contains transcript content. */
    end(): void
    /** Start a page at `el`, continuing page turns from that anchor. */
    goToElement(el: Element): void
    /** Start a new page grid at a document scroll destination. */
    goToPosition(y: number): void
    /** Re-measure after the content changed. */
    measure(): void
}

/**
 * `topInset` reserves a sticky header. `trailingSpace` is room at the document's
 * end that holds no content (a spacer that lets the last reply scroll to the
 * top): page turns stop once the content's end is readable, while a jump to an
 * element may still use that room.
 */
// Fractional layout leaves sub-pixel remainders: content ending under a pixel
// past a page boundary adds no page, and a real bottom under a pixel short of
// the computed one is still the bottom.
const SUBPIXEL_SLACK = 1

export function usePager(
    topInset: () => number = () => 0,
    trailingSpace: () => number = () => 0,
    step: () => number = () => settings.pageStep / 100,
    container: () => HTMLElement | null = () => null,
    active: () => boolean = () => true,
): Pager {
    const scrollY = () => container()?.scrollTop ?? window.scrollY
    const scrollHeight = () => container()?.scrollHeight ?? document.documentElement.scrollHeight
    const viewportHeight = () => container()?.clientHeight ?? window.innerHeight
    const bounds = ref<PagerBounds | null>(null)
    const availableHeight = ref(1)
    function pageHeight(): number {
        return availableHeight.value
    }

    const page = ref(0)
    const readableTop = ref(0)
    const readableHeight = ref(1)
    const guideTops = computed(() => {
        if (step() >= 1) return []
        // Match the integer turn distance, except at 50%: the merged guide
        // stays at the true midpoint (half a pixel from the step on odd heights).
        const distance = pageHeight() * (container() ? rootZoom() : 1)
        const upper = readableTop.value + readableHeight.value - distance
        const lower = readableTop.value + distance
        return step() === 0.5 ? [readableTop.value + readableHeight.value / 2] : [upper, lower]
    })
    // A jump can start a new grid at a reply rather than the document origin.
    // Page zero still starts at zero; its shortened turn never skips content.
    const gridShift = ref(0)
    // Pages are bounded by the reachable scroll range, not the content height:
    // the last page is the one the browser can actually scroll to, or the one
    // that shows the content's end if trailing space lies beyond it.
    const lastStop = ref(0)
    // A jump into the trailing space extends the grid to that anchor.
    const anchorStop = ref(0)
    const maxScroll = computed(() => Math.max(lastStop.value, anchorStop.value))
    const pageCount = computed(
        () => Math.max(1, Math.ceil((maxScroll.value + gridShift.value - SUBPIXEL_SLACK) / pageHeight()) + 1),
    )

    function currentPage(): number {
        // Only the real bottom is the last page: short of it, Next must still reach the rest.
        if (scrollY() >= maxScroll.value - SUBPIXEL_SLACK) {
            return pageCount.value - 1
        }
        const index = Math.floor((scrollY() + gridShift.value) / pageHeight())
        return Math.max(0, Math.min(pageCount.value - 2, index))
    }

    function measure() {
        // Integer steps survive browser scroll-offset rounding without advancing
        // past the readable area or falling back onto the previous page.
        readableTop.value = topInset()
        const element = container()
        const box = element?.getBoundingClientRect()
        readableHeight.value = Math.max(1, box ? box.height - topInset() : readableBottom() - readableTop.value)
        const nextBounds = box && element ? {
            left: box.left, right: box.right, top: box.top + topInset(), bottom: box.bottom,
            scrollbarWidth: element.offsetWidth - element.clientWidth,
        } : null
        if (JSON.stringify(bounds.value) !== JSON.stringify(nextBounds)) bounds.value = nextBounds
        if (box) readableTop.value = box.top + topInset()
        // Element scrollTop is in unzoomed CSS pixels, but Chrome rounds the
        // destination in physical pixels. Round before converting so a reverse
        // turn returns to the same pixel even under fractional interface zoom.
        const height = Math.max(1, Math.floor(readableHeight.value * step())) / (box ? rootZoom() : 1)
        const total = scrollHeight()
        const reachable = Math.max(0, total - viewportHeight())
        const contentEnd = total - Math.max(0, trailingSpace())
        lastStop.value = box ? reachable : Math.min(reachable, Math.max(0, Math.ceil(contentEnd - readableBottom())))
        if (height !== availableHeight.value) {
            availableHeight.value = height
            gridShift.value = 0
            anchorStop.value = 0
            page.value = currentPage()
        }
    }

    function syncFromScroll() {
        measure()
        page.value = currentPage()
    }

    function onScroll(event: Event) {
        if (event.target !== event.currentTarget && event.target !== document && event.target !== container()) return
        syncFromScroll()
    }

    watch([topInset, step], ([top, fraction], [previousTop, previousFraction]) => {
        const index = page.value
        // A sticky header can move up as a turn scrolls its outer padding away.
        // Keep that turn's start as the new grid anchor, not inside page zero.
        const keepAnchor = top < previousTop && fraction === previousFraction && index > 0
            && Math.abs(scrollY() - (index * pageHeight() - gridShift.value)) <= SUBPIXEL_SLACK
        measure()
        if (keepAnchor) {
            // Keep the shift within one page so page zero remains reachable.
            gridShift.value = (index * pageHeight() - scrollY()) % pageHeight()
        }
        page.value = currentPage()
    }, {flush: "sync"})

    function scrollToY(y: number) {
        const target = Math.max(0, Math.min(maxScroll.value, y))
        const el = container()
        if (el) el.scrollTop = target
        else window.scrollTo(0, target)
        page.value = currentPage()
    }

    function goTo(index: number) {
        measure()
        const target = Math.min(Math.max(0, index), pageCount.value - 1)
        // The last page is the reachable (readable) bottom itself, never a grid
        // line that falls a pixel short of it.
        scrollToY(target === pageCount.value - 1 ? maxScroll.value : target * pageHeight() - gridShift.value)
        page.value = target
    }

    function goToPosition(y: number) {
        measure()
        const target = Math.max(0, Math.min(Math.round(y), scrollHeight() - viewportHeight()))
        const index = Math.ceil(target / pageHeight())
        gridShift.value = index * pageHeight() - target
        anchorStop.value = target
        goTo(index)
    }

    /** One page-step in either direction from where the view really is. */
    function turn(forward: boolean) {
        measure()
        scrollToY(scrollY() + (forward ? 1 : -1) * pageHeight())
    }

    function turnKey(event: KeyboardEvent) {
        if (!active() || settings.displayProfile !== "eink" || event.defaultPrevented || event.altKey || event.ctrlKey || event.metaKey) return
        if (!(["n", "m", "PageUp", "PageDown"].includes(event.key))) return
        const target = event.target
        if (target instanceof Element && target.closest("input:not([type='radio']), textarea, select, [contenteditable]:not([contenteditable='false'])")) return
        const dialogs = [...document.querySelectorAll('[role="dialog"], dialog[open]')]
        const owner = container()?.closest('[role="dialog"], dialog[open]')
        if (dialogs.some(dialog => dialog !== owner && !dialog.classList.contains("ui-dialog-minimized") &&
            !dialog.closest('[hidden], [data-state="closed"], [data-size="minimized"]'))) return
        event.preventDefault()
        if (container()) event.stopImmediatePropagation()
        measure()
        const forward = event.key === "m" || event.key === "PageDown"
        turn(forward)
    }

    let observer: ResizeObserver | null = null
    const boundaries = new Set<Element>()
    function observeBoundaries() {
        if (!observer) return
        const current = new Set(document.querySelectorAll(".agent-composer, .answer-panel-layout"))
        const el = container()
        if (el) current.add(el)
        for (const boundary of boundaries) {
            if (!current.has(boundary)) {
                observer.unobserve(boundary)
                boundaries.delete(boundary)
            }
        }
        for (const boundary of current) {
            if (!boundaries.has(boundary)) {
                observer.observe(boundary)
                boundaries.add(boundary)
            }
        }
    }
    // Fixed bottom panels can resize without changing the body's dimensions.
    // A session loads its composer asynchronously, so refresh targets on updates.
    onUpdated(() => {
        observeBoundaries()
        measure()
    })
    onMounted(() => {
        measure()
        window.addEventListener("scroll", onScroll, {passive: true, capture: true})
        window.addEventListener("resize", syncFromScroll)
        window.addEventListener("keydown", turnKey)
        if (typeof ResizeObserver !== "undefined") {
            observer = new ResizeObserver(measure)
            observer.observe(document.body)
            observeBoundaries()
        }
    })
    onBeforeUnmount(() => {
        window.removeEventListener("scroll", onScroll, true)
        window.removeEventListener("resize", syncFromScroll)
        window.removeEventListener("keydown", turnKey)
        observer?.disconnect()
    })

    return {
        page,
        pageCount,
        guideTops,
        bounds,
        next: () => turn(true),
        prev: () => turn(false),
        end: () => {
            measure()
            anchorStop.value = 0
            goTo(pageCount.value - 1)
        },
        goToElement: (el) => {
            measure()
            const box = container()
            const delta = el.getBoundingClientRect().top - (box?.getBoundingClientRect().top ?? 0)
            const offset = delta - topInset()
            goToPosition(scrollY() + (box ? offset / rootZoom() : offset))
        },
        goToPosition,
        measure,
    }
}
