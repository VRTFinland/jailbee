// DOM rectangles and visualViewport use physical CSS pixels; fixed-position
// lengths inside a zoomed root are expressed in the root's CSS pixels.
export function viewportBounds() {
    const viewport = window.visualViewport
    const scale = parseFloat(getComputedStyle(document.documentElement).zoom) || 1
    const left = viewport?.offsetLeft ?? 0
    const top = viewport?.offsetTop ?? 0
    return {left, top, right: left + (viewport?.width ?? window.innerWidth),
        bottom: top + (viewport?.height ?? window.innerHeight), scale}
}

export function viewportListeners(callback: () => void, add: boolean) {
    const method = add ? "addEventListener" : "removeEventListener"
    window[method]("resize", callback)
    window[method]("scroll", callback, true)
    window.visualViewport?.[method]("resize", callback)
    window.visualViewport?.[method]("scroll", callback)
}
