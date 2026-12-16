import type {MenuEntry} from './components/ui/menuTree'

// The dashboard-level map never competes with text entry or an open overlay.
export function createCardFocus(root: HTMLElement) {
    return (key: string): boolean => {
        // Repository headings are cursor rows too (#267), in reading order with the cards.
        const cards = Array.from(root.querySelectorAll<HTMLElement>('[data-container], [data-repo-heading]')).filter(card => !card.closest('[hidden]'))
        if (!cards.length) return false
        const focused = document.activeElement
        const enclosing = focused?.closest<HTMLElement>('[data-container], [data-repo-heading]')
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
        // With marked containers Enter belongs to the list: it opens the bulk menu.
        if (key === 'Enter' && active && !document.querySelector('[data-bulk-selection]')) {
            openMenu(active.querySelector<HTMLElement>('[aria-label^="Actions for "]'))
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

// A synthetic click opens the same menu as pointer activation. Only that
// trigger's synchronous open handler can claim the shortcut's focus origin.
const shortcutOrigins = new WeakMap<HTMLElement, HTMLElement>()
export function openShortcutMenu(trigger: HTMLElement | null) {
    if (!trigger || trigger.matches(':disabled')) return
    const origin = document.activeElement
    if (!(origin instanceof HTMLElement) || origin === trigger || origin === document.body) {
        trigger.click()
        return
    }
    shortcutOrigins.set(trigger, origin)
    try { trigger.click() } finally { shortcutOrigins.delete(trigger) }
}

export function shortcutMenuOrigin(trigger: HTMLElement | null | undefined) {
    return trigger ? shortcutOrigins.get(trigger) : undefined
}

export function restoreShortcutMenuOrigin(origin: HTMLElement, trigger: HTMLElement | null | undefined) {
    // Do not reclaim focus already taken by another control or overlay.
    if (origin.isConnected && (document.activeElement === document.body || document.activeElement === trigger)) {
        origin.focus({preventScroll: true})
    }
}

export function keyboardOwned(target: EventTarget | null): boolean {
    return target instanceof Element && !!target.closest('input, textarea, select, [contenteditable]:not([contenteditable="false"]), [role="dialog"], [role="menu"]')
}
export function handleDashboardKey(event: KeyboardEvent, actions: {menu: () => void; help: () => void; move?: (key: string) => boolean}) {
    if (event.defaultPrevented || event.isComposing || document.querySelector('[role="dialog"], [role="menu"]')) return
    // The global listener runs in capture; leave sample navigation to the plot.
    if (['ArrowLeft', 'ArrowRight', 'Home', 'End'].includes(event.key)
        && event.target instanceof Element && event.target.closest('[data-host-history-plot]')) return
    if ((event.ctrlKey || event.metaKey) && !event.altKey && event.key.toLowerCase() === 'k') {
        event.preventDefault(); actions.menu(); return
    }
    if (keyboardOwned(event.target) || keyboardOwned(document.activeElement) || event.ctrlKey || event.metaKey || event.altKey) return
    if (event.key === '?') { event.preventDefault(); actions.help(); return }
    if (actions.move?.(event.key)) event.preventDefault()
}

/** Whether a menu letter is owned by an enabled row at the menu's root (groups are drawn inline there). */
export function rootHotkey(entries: readonly MenuEntry[], key: string): boolean {
    return entries.some(entry => entry.kind === 'group' ? rootHotkey(entry.items, key)
        : entry.hotkey === key && !(entry.kind !== 'submenu' && entry.disabled))
}

/**
 * Open a menu from its trigger after the current key dispatch ends; with `key`,
 * then press that key in the open menu, so a letter typed on a list is Enter plus
 * that letter: the menu's own hotkey handling runs a leaf or opens a submenu.
 */
export function openMenu(trigger: HTMLElement | null | undefined, key?: string) {
    // Open after the Enter dispatch ends; moving focus into a Reka
    // trigger during that same key event can activate it a second time.
    requestAnimationFrame(() => {
        if (!trigger?.isConnected) return
        trigger.click()
        if (key) pressInMenu(key, 10)
    })
}

function pressInMenu(key: string, frames: number) {
    requestAnimationFrame(() => {
        const menu = document.querySelector<HTMLElement>('[role="menu"]')
        if (!menu) { if (frames > 0) pressInMenu(key, frames - 1); return }
        const focused = document.activeElement instanceof HTMLElement && menu.contains(document.activeElement) ? document.activeElement : menu
        focused.dispatchEvent(new KeyboardEvent('keydown', {key, bubbles: true, cancelable: true}))
    })
}
