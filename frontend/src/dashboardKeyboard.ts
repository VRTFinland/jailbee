// The dashboard-level map never competes with text entry or an open overlay.
export function createCardFocus(root: HTMLElement) {
    return (key: string): boolean => {
        const cards = Array.from(root.querySelectorAll<HTMLElement>('[data-container]')).filter(card => !card.closest('[hidden]'))
        if (!cards.length) return false
        const focused = document.activeElement
        const enclosing = focused?.closest<HTMLElement>('[data-container]')
        const direction = ['j', 'ArrowDown', 'ArrowRight'].includes(key) ? 1 : ['k', 'ArrowUp', 'ArrowLeft'].includes(key) ? -1 : 0
        // A descendant keeps Enter, Escape and horizontal arrows (an inner widget such
        // as the agent timeline steps with them), and a closed menu trigger its arrows
        // (they open the menu); vertical arrows and j/k move on from the enclosing card.
        const vertical = ['j', 'k', 'ArrowDown', 'ArrowUp'].includes(key)
        if (enclosing && focused !== enclosing && (!vertical || focused?.closest('[aria-haspopup]'))) return false
        const active = enclosing
        const index = active ? cards.indexOf(active) : -1
        if (key === 'Escape' && active) {
            active.removeAttribute('data-keyboard-focus')
            ;(document.activeElement as HTMLElement)?.blur()
            return true
        }
        if (key === 'Enter' && active) {
            const trigger = active.querySelector<HTMLElement>('[aria-label^="Actions for "]')
            // Open after the Enter dispatch ends; moving focus into a Reka
            // trigger during that same key event can activate it a second time.
            requestAnimationFrame(() => { if (trigger?.isConnected) trigger.click() })
            return true
        }
        if (!direction) return false
        const next = index < 0 ? (direction > 0 ? 0 : cards.length - 1) : Math.max(0, Math.min(cards.length - 1, index + direction))
        cards.forEach((card, i) => { card.tabIndex = i === next ? 0 : -1; card.toggleAttribute('data-keyboard-focus', i === next) })
        cards[next].focus({preventScroll: true})
        cards[next].scrollIntoView?.({block: 'nearest'})
        return true
    }
}

export function keyboardOwned(target: EventTarget | null): boolean {
    return target instanceof Element && !!target.closest('input, textarea, select, [contenteditable]:not([contenteditable="false"]), [role="dialog"], [role="menu"]')
}
export function handleDashboardKey(event: KeyboardEvent, actions: {menu: () => void; help: () => void; move?: (key: string) => boolean}) {
    if (event.defaultPrevented || event.isComposing || keyboardOwned(event.target) || keyboardOwned(document.activeElement)
        || document.querySelector('[role="dialog"], [role="menu"]')) return
    if ((event.ctrlKey || event.metaKey) && !event.altKey && event.key.toLowerCase() === 'k') {
        event.preventDefault(); actions.menu(); return
    }
    if (event.ctrlKey || event.metaKey || event.altKey) return
    if (event.key === '?') { event.preventDefault(); actions.help(); return }
    if (actions.move?.(event.key)) event.preventDefault()
}
