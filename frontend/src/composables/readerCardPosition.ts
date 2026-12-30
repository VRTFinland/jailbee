import {computed, onBeforeUnmount, ref, watch, type Ref} from 'vue'
import {readItem, writeItem} from '../storage'

type Point = {x: number; y: number}
export const DEFAULT_READER_CARD_POSITION: Readonly<Point> = {x: 1, y: 0}
const DRAG_THRESHOLD = 6
const TOUCH_HOLD_MS = 350
const SNAP_DISTANCE = 16
// The card's surface and parts cover all of it, so a drag may start on any of them; the
// click after it is suppressed. A menu trigger acts on the press itself and stays a plain control.
const CONTROLS = ':is(a, button, input, select, textarea, summary, label, [tabindex]):not([data-card-surface], [data-card-target]:not([aria-haspopup="menu"]))'

function loadPosition(key: string): Point {
    const saved = readItem(key)?.split(',')
    if (saved?.length !== 2 || saved.some(value => value.trim() === '')) return DEFAULT_READER_CARD_POSITION
    const [x, y] = saved.map(Number) as [number, number]
    return x >= 0 && x <= 1 && y >= 0 && y <= 1 ? {x, y} : DEFAULT_READER_CARD_POSITION
}

// Fractions of the available travel keep edges anchored as the card or reader
// changes size. A constrained axis has no travel but retains its preference.
function fraction(offset: number, travel: number, preferred: number, snap: boolean) {
    if (travel <= 0) return preferred
    if (offset <= 0) return 0
    if (offset >= travel) return 1
    if (snap && Math.min(offset, travel - offset) <= SNAP_DISTANCE) return offset < travel / 2 ? 0 : 1
    return offset / travel
}

export function useReaderCardPosition(card: Ref<HTMLElement | undefined>, small: Ref<boolean>, enabled: () => boolean) {
    const key = computed(() => `jailbee.readerCardPosition.${small.value ? 'small' : 'large'}`)
    const preferred = ref<Point>(DEFAULT_READER_CARD_POSITION)
    const live = ref<Point>()
    const pressing = ref(false)
    const position = computed(() => live.value ?? preferred.value)
    let press: {id: number; x: number; y: number; origin: Point; target: Element; ready: boolean; touch: boolean} | undefined
    let hold: ReturnType<typeof setTimeout> | undefined
    let suppressClick: number | undefined

    function setPosition(point: Point) {
        preferred.value = point
        writeItem(key.value, `${point.x},${point.y}`)
    }

    function reset() { setPosition(DEFAULT_READER_CARD_POSITION) }

    function cancel() {
        clearTimeout(hold)
        press = undefined
        pressing.value = false
        live.value = undefined
        window.removeEventListener('pointermove', move)
        window.removeEventListener('pointerup', end)
        window.removeEventListener('pointercancel', end)
        window.removeEventListener('blur', cancel)
    }

    watch([key, enabled], ([storageKey, interactive]) => {
        cancel()
        if (interactive) preferred.value = loadPosition(storageKey)
    }, {immediate: true})
    watch(card, cancel)
    onBeforeUnmount(cancel)

    function down(event: PointerEvent) {
        if (!event.isPrimary || event.button !== 0 || !enabled() || !(event.target instanceof Element) || !card.value) return
        suppressClick = undefined
        if (event.target.closest(CONTROLS)) return
        const rect = card.value.getBoundingClientRect()
        const touch = event.pointerType === 'touch'
        press = {id: event.pointerId, x: event.clientX, y: event.clientY, origin: {x: rect.left, y: rect.top}, target: event.target, ready: !touch, touch}
        pressing.value = true
        if (touch) hold = setTimeout(() => { if (press) press.ready = true }, TOUCH_HOLD_MS)
        window.addEventListener('pointermove', move)
        window.addEventListener('pointerup', end)
        window.addEventListener('pointercancel', end)
        window.addEventListener('blur', cancel)
    }

    function draggedPosition(event: PointerEvent, snap: boolean): Point | undefined {
        const frame = card.value?.parentElement?.getBoundingClientRect()
        const rect = card.value?.getBoundingClientRect()
        if (!press || !frame || !rect) return
        return {
            x: fraction(press.origin.x + event.clientX - press.x - frame.left, frame.width - rect.width, preferred.value.x, snap),
            y: fraction(press.origin.y + event.clientY - press.y - frame.top, frame.height - rect.height, preferred.value.y, snap),
        }
    }

    function move(event: PointerEvent) {
        if (!press || event.pointerId !== press.id) return
        if (!live.value && Math.hypot(event.clientX - press.x, event.clientY - press.y) < DRAG_THRESHOLD) return
        if (!press.ready) { cancel(); return }
        if (!live.value) {
            // A live update may have replaced the pressed element since.
            const target = press.target.isConnected ? press.target : card.value
            target?.setPointerCapture(event.pointerId)
        }
        live.value = draggedPosition(event, false)
    }

    function end(event: PointerEvent) {
        if (!press || event.pointerId !== press.id) return
        if (live.value && event.type === 'pointerup') {
            const placed = draggedPosition(event, true)
            if (placed) setPosition(placed)
            suppressClick = event.pointerId
        }
        cancel()
    }

    function click(event: MouseEvent) {
        // Pointer capture routes the release click back to the original surface.
        if (event.detail === 0 || !('pointerId' in event) || event.pointerId !== suppressClick) return
        suppressClick = undefined
        event.preventDefault()
        event.stopImmediatePropagation()
    }

    function touchmove(event: TouchEvent) {
        // Before the hold the browser handles the pan (and cancels the pointer).
        // After the hold, claim the first movement before native scrolling starts.
        if (press?.touch && press.ready && event.touches.length === 1 && event.cancelable) event.preventDefault()
    }

    function contextmenu(event: MouseEvent) {
        if (!press?.touch) return
        event.preventDefault()
        event.stopImmediatePropagation()
    }

    return {position, dragging: computed(() => live.value !== undefined), pressing, reset, down, click, touchmove, contextmenu}
}
