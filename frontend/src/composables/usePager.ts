// Page turns for the e-ink profile: the document is cut into viewport-sized
// pages and moved a page at a time, jumping (never smooth-scrolling) so the
// screen repaints once per turn. The bottom guard or composer bounds the
// readable area; a view with a sticky header reserves that too.
import {computed, onBeforeUnmount, onMounted, ref, watch, type ComputedRef, type Ref} from "vue"

import {settings} from "../settings"
import {readableBottom} from "./readableBottom"

export interface Pager {
    /** Zero-based current page. */
    page: Ref<number>
    pageCount: ComputedRef<number>
    /** Viewport position of the previous page's bottom, or no guide. */
    guideTop: Ref<number | null>
    next(): void
    prev(): void
    /** Jump to the last page that contains transcript content. */
    end(): void
    /** Start a page at `el`, continuing page turns from that anchor. */
    goToElement(el: Element): void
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
): Pager {
    const availableHeight = ref(1)
    function pageHeight(): number {
        return availableHeight.value
    }

    const page = ref(0)
    const guideTop = ref<number | null>(null)
    // The turn's own scroll event must not erase its newly drawn guide.
    let turnScroll: number | null = null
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
        if (window.scrollY >= maxScroll.value - SUBPIXEL_SLACK) {
            return pageCount.value - 1
        }
        const index = Math.floor((window.scrollY + gridShift.value) / pageHeight())
        return Math.max(0, Math.min(pageCount.value - 2, index))
    }

    function measure() {
        // Integer steps survive browser scroll-offset rounding without advancing
        // past the readable area or falling back onto the previous page.
        const height = Math.max(1, Math.floor((readableBottom() - topInset()) * step()))
        const scrollHeight = document.documentElement.scrollHeight
        const reachable = Math.max(0, scrollHeight - window.innerHeight)
        const contentEnd = scrollHeight - Math.max(0, trailingSpace())
        lastStop.value = Math.min(reachable, Math.max(0, Math.ceil(contentEnd - readableBottom())))
        if (height !== availableHeight.value) {
            guideTop.value = null
            turnScroll = null
            availableHeight.value = height
            gridShift.value = 0
            anchorStop.value = 0
            page.value = currentPage()
        }
    }

    function syncFromScroll() {
        if (turnScroll === null || Math.abs(window.scrollY - turnScroll) > SUBPIXEL_SLACK) {
            guideTop.value = null
        }
        turnScroll = null
        measure()
        page.value = currentPage()
    }

    watch([topInset, step], ([top, fraction], [previousTop, previousFraction]) => {
        const index = page.value
        // A sticky header can move up as a turn scrolls its outer padding away.
        // Keep that turn's start as the new grid anchor, not inside page zero.
        const keepAnchor = top < previousTop && fraction === previousFraction && index > 0
            && Math.abs(window.scrollY - (index * pageHeight() - gridShift.value)) <= SUBPIXEL_SLACK
        measure()
        if (keepAnchor) {
            // Keep the shift within one page so page zero remains reachable.
            gridShift.value = (index * pageHeight() - window.scrollY) % pageHeight()
        }
        page.value = currentPage()
    }, {flush: "sync"})

    /**
     * Jump to `y` and, for a partial-step page turn (`drawGuide`), draw the guide at the edge of the
     * old view that is still on screen: the old bottom edge after a turn down, the
     * old top edge after a turn up. The guide is a viewport position, so it stays
     * where it was drawn until the next turn or scroll.
     */
    function scrollToY(y: number, drawGuide: boolean) {
        guideTop.value = null
        const previousY = window.scrollY
        const previousBottom = previousY + readableBottom()
        const previousTop = previousY + topInset()
        y = Math.max(0, Math.min(maxScroll.value, y))
        turnScroll = y
        window.scrollTo(0, y)
        page.value = currentPage()
        if (drawGuide && step() < 1 && window.scrollY !== previousY) {
            const top = (window.scrollY > previousY ? previousBottom : previousTop) - window.scrollY
            if (top > topInset() && top < readableBottom()) guideTop.value = top
        }
    }

    function goTo(index: number) {
        measure()
        const target = Math.min(Math.max(0, index), pageCount.value - 1)
        // The last page is the reachable (readable) bottom itself, never a grid
        // line that falls a pixel short of it.
        scrollToY(target === pageCount.value - 1 ? maxScroll.value : target * pageHeight() - gridShift.value, false)
        page.value = target
    }

    /** One page-step in either direction from where the view really is. */
    function turn(forward: boolean) {
        measure()
        scrollToY(window.scrollY + (forward ? 1 : -1) * pageHeight(), true)
    }

    function turnKey(event: KeyboardEvent) {
        if (settings.displayProfile !== "eink" || event.defaultPrevented || event.altKey || event.ctrlKey || event.metaKey) return
        if (!(["n", "m", "PageUp", "PageDown"].includes(event.key))) return
        const target = event.target
        if (target instanceof Element && target.closest("input:not([type='radio']), textarea, select, [contenteditable]:not([contenteditable='false'])")) return
        if (document.querySelector('[role="dialog"], dialog[open]')) return
        event.preventDefault()
        measure()
        const forward = event.key === "m" || event.key === "PageDown"
        turn(forward)
    }

    let observer: ResizeObserver | null = null
    onMounted(() => {
        measure()
        window.addEventListener("scroll", syncFromScroll, {passive: true})
        window.addEventListener("resize", syncFromScroll)
        window.addEventListener("keydown", turnKey)
        if (typeof ResizeObserver !== "undefined") {
            observer = new ResizeObserver(measure)
            observer.observe(document.body)
        }
    })
    onBeforeUnmount(() => {
        window.removeEventListener("scroll", syncFromScroll)
        window.removeEventListener("resize", syncFromScroll)
        window.removeEventListener("keydown", turnKey)
        observer?.disconnect()
    })

    return {
        page,
        pageCount,
        guideTop,
        next: () => turn(true),
        prev: () => turn(false),
        end: () => {
            measure()
            anchorStop.value = 0
            goTo(pageCount.value - 1)
        },
        goToElement: (el) => {
            measure()
            const top = el.getBoundingClientRect().top + window.scrollY
            const target = Math.max(0, Math.round(top - topInset()))
            const index = Math.ceil(target / pageHeight())
            gridShift.value = index * pageHeight() - target
            anchorStop.value = Math.min(target, Math.max(0, document.documentElement.scrollHeight - window.innerHeight))
            goTo(index)
        },
        measure,
    }
}
