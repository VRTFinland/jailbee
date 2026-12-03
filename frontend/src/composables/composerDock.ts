import {onBeforeUnmount, onMounted, ref, type Ref} from "vue"
import {rootZoom} from "./rootZoom"

/**
 * How far the bottom composer reaches up from the viewport bottom, in layout
 * pixels (0 where no composer shows). Side panels end above it. The composer
 * is measured, not assumed: it may render after the panel (a deep link opens
 * before the chat loads) or be replaced, so a DOM observer follows which
 * composer element is current. The observer watches only the routed view
 * (`viewRoot`), not the whole document: dialogs and menus mount elsewhere.
 */
export function useComposerDock(viewRoot: () => HTMLElement | null): Ref<number> {
    const dockBottom = ref(0)
    let composerObserver: ResizeObserver | undefined
    let composerWatcher: MutationObserver | undefined
    let observed: HTMLElement | null = null
    const current = () => viewRoot()?.querySelector<HTMLElement>(".agent-composer") ?? null
    function measure() {
        const composer = current()
        if (composer !== observed) {
            composerObserver?.disconnect()
            if (composer) composerObserver?.observe(composer)
            observed = composer
        }
        dockBottom.value = composer && !composer.classList.contains('collapsed') ? Math.max(0, (window.innerHeight - composer.getBoundingClientRect().top) / rootZoom()) : 0
    }
    onMounted(() => {
        composerObserver = typeof ResizeObserver === "undefined" ? undefined : new ResizeObserver(measure)
        composerWatcher = typeof MutationObserver === "undefined" ? undefined : new MutationObserver(records => {
            if (current() !== observed || records.some(record => record.target === observed)) measure()
        })
        const root = viewRoot()
        if (root) composerWatcher?.observe(root, {childList: true, subtree: true, attributes: true, attributeFilter: ['class']})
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
