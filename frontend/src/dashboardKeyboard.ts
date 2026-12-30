import type {MenuEntry} from './components/ui/menuTree'

/** What the card grid's keys move between: cards and, as in the table, repository headings (#267). */
export const GRID_STOP = '[data-container], [data-repo-heading]'

export interface Box {left: number; right: number; top: number; bottom: number}

/**
 * The box an arrow leads to, as an index into `boxes`: Left and Right stay in the
 * visual row, Up and Down go to the nearest row and there to the box at `x`.
 * Without a box that way it is `from` itself.
 */
export function neighbour(boxes: readonly Box[], from: number, key: string, x: number): number {
    const own = boxes[from]
    const nearest = (candidates: number[], distance: (box: Box) => number) => candidates
        .reduce((best, index) => best < 0 || distance(boxes[index]) < distance(boxes[best]) ? index : best, -1)
    const all = boxes.map((_box, index) => index).filter(index => index !== from)
    if (key === 'ArrowLeft' || key === 'ArrowRight') {
        const right = key === 'ArrowRight'
        const beside = all.filter(index => {
            const box = boxes[index]
            const shared = Math.min(box.bottom, own.bottom) - Math.max(box.top, own.top)
            return shared > Math.min(box.bottom - box.top, own.bottom - own.top) / 2 && (right ? box.left >= own.right - 1 : box.right <= own.left + 1)
        })
        const next = nearest(beside, box => right ? box.left : -box.right)
        return next < 0 ? from : next
    }
    const down = key === 'ArrowDown'
    const beyond = all.filter(index => down ? boxes[index].top >= own.bottom - 1 : boxes[index].bottom <= own.top + 1)
    const first = nearest(beyond, box => down ? box.top : -box.bottom)
    if (first < 0) return from
    const edge = boxes[first]
    const row = beyond.filter(index => boxes[index].top < edge.bottom && boxes[index].bottom > edge.top)
    // Inside a box beats beside it, and a nearer centre settles the rest.
    return nearest(row, box => Math.max(box.left - x, x - box.right, 0) * 1e4 + Math.abs((box.left + box.right) / 2 - x))
}

/**
 * The stop a movement key leads to: `j`/`k` in reading order, arrows by geometry.
 * Vertical moves keep their column across shorter rows and full-width headings.
 */
export function createGridMover() {
    let column: {stop: HTMLElement; x: number} | undefined
    return (stops: readonly HTMLElement[], current: HTMLElement | null, key: string): HTMLElement | undefined => {
        const forward = ['j', 'ArrowDown', 'ArrowRight'].includes(key)
        if (!stops.length || (!forward && !['k', 'ArrowUp', 'ArrowLeft'].includes(key))) return undefined
        const from = current ? stops.indexOf(current) : -1
        if (from < 0) return forward ? stops[0] : stops[stops.length - 1]
        if (key === 'j' || key === 'k') return stops[Math.max(0, Math.min(stops.length - 1, from + (forward ? 1 : -1)))]
        const boxes = stops.map(stop => stop.getBoundingClientRect())
        const x = column?.stop === current ? column.x : (boxes[from].left + boxes[from].right) / 2
        const next = stops[neighbour(boxes, from, key, x)]
        column = key === 'ArrowUp' || key === 'ArrowDown' ? {stop: next, x} : undefined
        return next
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
// The dashboard-level map never competes with text entry or an open overlay.
export function handleDashboardKey(event: KeyboardEvent, actions: {menu: () => void; help: () => void; move?: (key: string, event: KeyboardEvent) => boolean}) {
    if (event.defaultPrevented || event.isComposing || document.querySelector('[role="dialog"], [role="menu"]')) return
    // The global listener runs in capture; leave sample navigation to the plot.
    if (['ArrowLeft', 'ArrowRight', 'Home', 'End'].includes(event.key)
        && event.target instanceof Element && event.target.closest('[data-host-history-plot]')) return
    if ((event.ctrlKey || event.metaKey) && !event.altKey && event.key.toLowerCase() === 'k') {
        event.preventDefault(); actions.menu(); return
    }
    if (keyboardOwned(event.target) || keyboardOwned(document.activeElement) || event.ctrlKey || event.metaKey || event.altKey) return
    if (event.key === '?') { event.preventDefault(); actions.help(); return }
    if (actions.move?.(event.key, event)) event.preventDefault()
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
