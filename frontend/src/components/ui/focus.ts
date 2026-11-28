export function focusUnlessCoarseText(target: HTMLElement | null | undefined): void {
    if (!target) return
    const text = target.matches('textarea, input:not([type=radio]):not([type=checkbox]), [contenteditable=true]')
    if (text && window.matchMedia?.('(pointer: coarse)').matches) return
    target.focus()
}
