import {computed, nextTick, onBeforeUnmount, shallowRef, watch, type Ref} from 'vue'
import {safeAreaBottom} from '../../composables/readableBottom'
import {rootZoom} from '../../composables/rootZoom'
import {viewportBounds, viewportListeners} from './viewportPlacement'

const FLYOUT_QUERY = '(pointer: fine) and (min-width: 48rem)'
const EDITABLE = 'input, textarea, select, [contenteditable="true"]'
const PANEL = '[data-submenu-level]'
const ROW = '[data-submenu]:not([aria-disabled="true"]):not(:disabled)'
const CONTROL = '[role="menuitem"], [role="menuitemradio"], a[href], button:not(:disabled), [role="link"][tabindex="0"]'
const ACTION_KEYS = ['ArrowDown', 'ArrowUp', 'Home', 'End']
const DISABLED = '[aria-disabled="true"], [data-disabled], :disabled'

function consume(event: KeyboardEvent) {
    event.preventDefault()
    event.stopPropagation()
}

interface Level<T> {value: T; label: string; origin: HTMLElement | null; key?: string}

/** Navigation shared by dropdown menus and the menu rows in anchored dialogs. */
export function useSubmenus<T>(open: Ref<boolean>, options: {
    mode?: () => 'replace' | undefined
    prepareFocus?: (level: number, returning: boolean, row?: HTMLElement) => void
    shortcut?: (event: KeyboardEvent) => boolean
} = {}) {
    const path = shallowRef<Level<T>[]>([])
    const media = window.matchMedia?.(FLYOUT_QUERY)
    const wide = shallowRef(media?.matches ?? false)
    const hasRoom = shallowRef(true)
    const flyout = computed(() => wide.value && options.mode?.() !== 'replace' && hasRoom.value)
    const panels = new Map<number, HTMLElement>()
    let observer: ResizeObserver | undefined

    const panel = (level = path.value.length) => panels.get(level)
    const setPanel = (level: number, element: HTMLElement | null) => {
        if (element) panels.set(level, element)
        else panels.delete(level)
    }
    function ownLevel(target: EventTarget | null) {
        if (!(target instanceof Element)) return undefined
        const owner = target.closest(PANEL)
        for (const [level, element] of panels) if (owner === element) return level
        return undefined
    }
    function reset() {
        path.value = []
        hasRoom.value = true
    }
    function onMediaChange() {
        const changed = wide.value !== media?.matches
        wide.value = media?.matches ?? false
        if (changed && path.value.length) { reset(); void nextTick(() => panel()?.focus({preventScroll: true})) }
    }
    media?.addEventListener?.('change', onMediaChange)
    watch(open, value => { if (!value) reset() })

    function position() {
        if (!flyout.value || !path.value.length) return
        const root = panel(0)?.closest<HTMLElement>('.ui-popup')
        if (!root) return
        const rootBox = root.getBoundingClientRect()
        const viewport = viewportBounds()
        const scale = viewport.scale
        let leftEdge = rootBox.left
        let rightEdge = rootBox.right
        for (const [i, entry] of path.value.entries()) {
            const child = panel(i + 1)
            if (!child || !entry.origin || !entry.origin.isConnected) continue
            const parentBox = i ? panel(i)?.getBoundingClientRect() ?? rootBox : rootBox
            const row = entry.origin.getBoundingClientRect()
            child.style.maxWidth = ''
            const css = getComputedStyle(child)
            const gap = parseFloat(css.paddingTop) || 0
            const inset = gap + child.clientTop
            const desired = (parseFloat(css.width) || 0) * scale
            const minimum = (parseFloat(css.minWidth) || 0) * scale
            const xRight = parentBox.right + gap * scale
            const xLeft = parentBox.left - gap * scale
            const roomRight = xRight >= rightEdge ? viewport.right - xRight - gap * scale : -1
            const roomLeft = xLeft <= leftEdge ? xLeft - viewport.left - gap * scale : -1
            const right = roomRight >= desired || (roomLeft < desired && roomRight >= roomLeft)
            const available = right ? roomRight : roomLeft
            if (available < minimum && desired > 0) {
                // A zoomed viewport or a very deep path may have no unused side.
                hasRoom.value = false
                void nextTick(() => focusFirst(path.value.length))
                return
            }
            const width = Math.min(desired, available)
            const left = right ? xRight : xLeft - width
            const bottom = viewport.bottom - gap * scale - safeAreaBottom()
            const firstRow = child.querySelector<HTMLElement>('button, a[href], [role="menuitem"]')
            const firstHeight = firstRow?.getBoundingClientRect().height ?? 0
            const top = Math.max(viewport.top + gap * scale, Math.min(row.top - inset * scale, bottom - firstHeight - 2 * inset * scale))
            child.style.left = `${(left - rootBox.left) / scale - root.clientLeft}px`
            child.style.top = `${(top - rootBox.top) / scale - root.clientTop}px`
            child.style.maxWidth = `${Math.max(0, available) / scale}px`
            child.style.maxHeight = `${Math.max(0, bottom - top) / scale}px`
            leftEdge = Math.min(leftEdge, left)
            rightEdge = Math.max(rightEdge, left + width)
        }
    }
    watch([flyout, path], () => {
        viewportListeners(position, false)
        observer?.disconnect()
        if (!flyout.value || !path.value.length) return
        position()
        viewportListeners(position, true)
        if (typeof ResizeObserver !== 'undefined') {
            observer = new ResizeObserver(position)
            const root = panel(0)?.closest('.ui-popup')
            if (root) observer.observe(root)
            for (const {origin} of path.value) if (origin) observer.observe(origin)
        }
    }, {flush: 'post'})
    onBeforeUnmount(() => {
        media?.removeEventListener?.('change', onMediaChange)
        viewportListeners(position, false)
        observer?.disconnect()
    })

    function focusFirst(level: number) {
        options.prepareFocus?.(level, false)
        if (!path.value[level - 1]) return
        const items = rows(level, CONTROL)
        const target = items.find(row => !row.hasAttribute('data-back')) ?? items[0] ?? panel(level)
        target?.focus({preventScroll: !panel(level)?.querySelector('.ui-menu-card-header')})
    }
    async function enter(value: T, label: string, origin: HTMLElement | null = null) {
        const from = origin ? ownLevel(origin) : path.value.length
        if (from === undefined) return
        if (from === 0) hasRoom.value = Boolean(origin)
        const level = {value, label, origin, key: origin?.dataset.submenu}
        path.value = [...path.value.slice(0, from), level]
        await nextTick()
        if (path.value[from] !== level) return
        position()
        if (!panel(from + 1)) await nextTick() // geometry may have switched to replacement
        focusFirst(from + 1)
    }
    async function back() {
        const removed = path.value.at(-1)
        if (!removed) return
        path.value = path.value.slice(0, -1)
        if (!path.value.length) hasRoom.value = true
        const depth = path.value.length
        await nextTick()
        // Prepare the page that holds the opener before filtering out hidden rows.
        const origin = removed.origin?.isConnected ? removed.origin :
            Array.from(panel()?.querySelectorAll<HTMLElement>(ROW) ?? []).find(row => row.dataset.submenu === removed.key)
        options.prepareFocus?.(depth, true, origin)
        const target = origin ?? rows(depth, CONTROL)[0] ?? panel()
        target?.focus({preventScroll: true})
    }
    function rows(level: number, selector: string) {
        const all = Array.from(panel(level)?.querySelectorAll<HTMLElement>(selector) ?? [])
            .filter(row => !row.closest('[hidden], [inert], [data-folded]') && ownLevel(row) === level && row.checkVisibility?.() !== false)
        const actions = all.filter(row => !row.closest('.ui-menu-card-header'))
        return actions.some(row => !row.hasAttribute('data-back')) ? actions : all
    }
    function onEscape(event: KeyboardEvent) {
        // Both Reka shells use DismissableLayer. Let it dismiss the topmost
        // overlay at the root; cancel dismissal while returning from a submenu.
        if (event.defaultPrevented || !path.value.length) return
        void back()
        consume(event)
    }
    function onKey(event: KeyboardEvent) {
        const target = event.target
        if (!open.value || event.defaultPrevented || event.ctrlKey || event.metaKey || event.altKey || !(target instanceof Element) || target.closest(EDITABLE)) return
        const level = ownLevel(target) ?? path.value.length
        if (event.key === 'ArrowLeft' && path.value.length) {
            void back()
            consume(event)
        } else if (event.key === 'ArrowRight') {
            const row = target.closest<HTMLElement>(ROW)
            if (row && ownLevel(row) === level && !row.matches(DISABLED)) { consume(event); row.click() }
        } else if (ACTION_KEYS.includes(event.key)) {
            const header = panel(level)?.querySelector<HTMLElement>('.ui-menu-card-header')
            const primary = header?.querySelector<HTMLElement>('a[href]:not([tabindex="-1"])')
            const actions = rows(level, CONTROL).filter(row => !row.hasAttribute('data-back'))
            if (event.key === 'ArrowUp' && primary && target === actions[0]) {
                consume(event)
                primary.focus()
                return
            }
            const items = rows(level, CONTROL)
            if (!items.length) return
            const index = items.indexOf(document.activeElement as HTMLElement)
            const next = event.key === 'Home' || (event.key === 'ArrowDown' && index < 0) ? 0
                : event.key === 'End' || index < 0 ? items.length - 1
                : (index + (event.key === 'ArrowDown' ? 1 : -1) + items.length) % items.length
            consume(event)
            const nextRow = items[next]
            nextRow?.focus()
            const levelPanel = panel(level)
            if (nextRow && levelPanel && header) {
                const overlap = header.getBoundingClientRect().bottom - nextRow.getBoundingClientRect().top
                // Rectangles are in viewport pixels; scrollTop is in the zoomed root's CSS pixels.
                if (overlap > 0) levelPanel.scrollTop -= Math.ceil(overlap / rootZoom())
            }
        } else {
            const hotkey = rows(level, '[data-hotkey]').find(row => row.dataset.hotkey === event.key && !row.matches(DISABLED))
            if (hotkey) { consume(event); hotkey.click() }
            else if (options.shortcut?.(event)) consume(event)
        }
    }
    return {path, flyout, panel, setPanel, reset, enter, back, onKey, onEscape}
}

export type Submenus<T> = ReturnType<typeof useSubmenus<T>>
