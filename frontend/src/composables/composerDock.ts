import {onBeforeUnmount, onMounted, ref, type Ref} from "vue"
import {rootZoom} from "./rootZoom"

/**
 * How far the bottom composer reaches up from the viewport bottom, in layout
 * pixels (0 where no composer shows). Side panels end above it. The composer
 * is measured, not assumed: it may render after the panel (a deep link opens
 * before the chat loads) or be replaced, so a DOM observer follows which
 * composer element is current.
 */
export function useComposerDock(): Ref<number> {
    const dockBottom = ref(0)
    let composerObserver: ResizeObserver | undefined
    let composerWatcher: MutationObserver | undefined
    let observed: HTMLElement | null = null
    const current = () => document.querySelector<HTMLElement>(".agent-composer")
    function measure() {
        const composer = current()
        if (composer !== observed) {
            composerObserver?.disconnect()
            if (composer) composerObserver?.observe(composer)
            observed = composer
        }
        dockBottom.value = composer ? Math.max(0, (window.innerHeight - composer.getBoundingClientRect().top) / rootZoom()) : 0
    }
    onMounted(() => {
        composerObserver = typeof ResizeObserver === "undefined" ? undefined : new ResizeObserver(measure)
        composerWatcher = typeof MutationObserver === "undefined" ? undefined : new MutationObserver(() => {
            if (current() !== observed) measure()
        })
        composerWatcher?.observe(document.body, {childList: true, subtree: true})
        window.addEventListener("resize", measure)
        measure()
    })
    onBeforeUnmount(() => {
        window.removeEventListener("resize", measure)
        composerObserver?.disconnect()
        composerWatcher?.disconnect()
    })
    return dockBottom
}
