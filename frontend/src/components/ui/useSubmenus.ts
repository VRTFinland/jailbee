import {computed, nextTick, onBeforeUnmount, shallowRef, watch, type Ref} from 'vue'
import {safeAreaBottom} from '../../composables/readableBottom'
import {viewportBounds, viewportListeners} from './viewportPlacement'

const FLYOUT_QUERY = '(pointer: fine) and (min-width: 48rem)'
const HOVER_DELAY = 200
const EDITABLE = 'input, textarea, select, [contenteditable="true"]'
const PANEL = '[data-submenu-level]'
const ROW = '[data-submenu]:not([aria-disabled="true"]):not(:disabled)'

interface Level<T> {value: T; label: string; origin: HTMLElement | null; key?: string}

/** Navigation shared by dropdown menus and the menu rows in anchored dialogs. */
export function useSubmenus<T>(open: Ref<boolean>, options: {
    mode?: () => 'replace' | undefined
    firstRow?: (level: T) => string
    prepareFocus?: (level: number, returning: boolean, row?: HTMLElement) => void
} = {}) {
    const path = shallowRef<Level<T>[]>([])
    const media = window.matchMedia?.(FLYOUT_QUERY)
    const wide = shallowRef(media?.matches ?? false)
    const hasRoom = shallowRef(true)
    const flyout = computed(() => wide.value && options.mode?.() !== 'replace' && hasRoom.value)
    const panels = new Map<number, HTMLElement>()
    let hover: ReturnType<typeof setTimeout> | undefined
    let hovering: HTMLElement | undefined
    let observer: ResizeObserver | undefined
    let pointer: {x: number; y: number} | undefined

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
    function cancelHover() {
        clearTimeout(hover)
        hovering = undefined
    }
    function reset() {
        cancelHover()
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
        cancelHover()
    })

    function focusFirst(level: number) {
        options.prepareFocus?.(level, false)
        const item = path.value[level - 1]
        if (!item) return
        const target = panel(level)?.querySelector<HTMLElement>(options.firstRow?.(item.value) ?? 'a[href], button:not(:disabled):not([data-back]), [role="menuitem"]:not([data-back])')
        if (target && !target.closest('[hidden]')) target.focus({preventScroll: true})
        else panel(level)?.querySelector<HTMLElement>('[data-back]')?.focus({preventScroll: true})
    }
    async function enter(value: T, label: string, origin: HTMLElement | null = null) {
        cancelHover()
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
        cancelHover()
        const removed = path.value.at(-1)
        if (!removed) return
        path.value = path.value.slice(0, -1)
        if (!path.value.length) hasRoom.value = true
        const depth = path.value.length
        await nextTick()
        const origin = removed.origin?.isConnected ? removed.origin :
            Array.from(panel()?.querySelectorAll<HTMLElement>(ROW) ?? []).find(row => row.dataset.submenu === removed.key)
        options.prepareFocus?.(depth, true, origin)
        const target = origin ?? panel()?.querySelector<HTMLElement>('a[href], button:not(:disabled), [role="menuitem"]') ?? panel()
        target?.focus({preventScroll: true})
    }
    function pointerMove(event: PointerEvent) {
        if (event.pointerType === 'mouse') pointer = {x: event.clientX, y: event.clientY}
    }
    function pointerOver(event: PointerEvent) {
        if (!flyout.value || event.pointerType !== 'mouse') return
        const row = (event.target as Element).closest<HTMLElement>('[role="menuitem"], button, a[href]')
        if (!row || row === hovering || row.contains(event.relatedTarget as Node | null)) return
        const from = ownLevel(row)
        if (from === undefined || path.value[from]?.origin === row) return
        cancelHover()
        const child = panel(from + 1)?.getBoundingClientRect()
        const toward = child && pointer && event.clientY >= child.top - 20 && event.clientY <= child.bottom + 20 &&
            (child.left > pointer.x ? event.clientX > pointer.x : event.clientX < pointer.x)
        hovering = row
        const apply = () => {
            if (row.isConnected) {
                if (row.matches(ROW)) row.click()
                else path.value = path.value.slice(0, from)
            }
            cancelHover()
        }
        if (row.matches(ROW) || toward) hover = setTimeout(apply, HOVER_DELAY)
        else apply()
    }
    function pointerOut(event: PointerEvent) {
        if (hovering?.contains(event.target as Node) && !hovering.contains(event.relatedTarget as Node | null)) cancelHover()
    }
    function onKey(event: KeyboardEvent) {
        if (event.ctrlKey || event.metaKey || event.altKey || (event.target as Element)?.closest?.(EDITABLE)) return false
        const row = (event.target as Element)?.closest?.<HTMLElement>(ROW)
        if (event.key === 'ArrowRight' && row && ownLevel(row) !== undefined) row.click()
        else if (['Escape', 'ArrowLeft'].includes(event.key) && path.value.length) void back()
        else return false
        event.preventDefault()
        event.stopPropagation()
        return true
    }
    function rows(event: KeyboardEvent, selector: string) {
        const level = ownLevel(event.target) ?? path.value.length
        return Array.from(panel(level)?.querySelectorAll<HTMLElement>(selector) ?? [])
            .filter(row => !row.closest('[hidden]') && ownLevel(row) === level)
    }
    return {path, flyout, panel, setPanel, reset, enter, back, pointerOver, pointerOut, pointerMove, onKey, rows}
}

export type Submenus<T> = ReturnType<typeof useSubmenus<T>>
