/** Convert viewport rectangle measurements to lengths inside the zoomed root. */
export function rootZoom(): number {
    return parseFloat(getComputedStyle(document.documentElement).zoom) || 1
}
