import {rootZoom} from "./rootZoom"

/** Bottom safe area in viewport pixels, accounting for root CSS zoom. */
export function safeAreaBottom(): number {
    const value = getComputedStyle(document.documentElement).getPropertyValue("--safe-area-bottom")
    return (parseFloat(value) || 0) * rootZoom()
}

/** The top of the controls or the device safe area. */
export function readableBottom(): number {
    // Floating controls live in the side margin, not in the readable column.
    const panel = document.querySelector(".answer-panel-layout")
    const transcript = document.querySelector(".transcript")
    if (panel && transcript) {
        const rect = panel.getBoundingClientRect()
        const content = transcript.getBoundingClientRect()
        if (rect.height > 0 && rect.left < content.right && rect.right > content.left) return rect.top
    }
    const composer = document.querySelector(".agent-composer")
    if (composer && composer.getBoundingClientRect().height > 0) return composer.getBoundingClientRect().top
    return window.innerHeight - safeAreaBottom()
}
