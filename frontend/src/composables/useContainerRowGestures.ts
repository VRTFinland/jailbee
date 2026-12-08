import {onBeforeUnmount, ref, watch} from 'vue'
import {useDashboard} from '../dashboard'

export interface RowSelectionGesture {shiftKey: boolean; ctrlKey: boolean}

/** Selection and context actions have the same pointer semantics on cards and table rows. */
export function useContainerRowGestures(
    props: {row: {name: string}; compact?: boolean; selectionEnabled?: boolean; selecting?: boolean},
    select: (gesture: RowSelectionGesture) => void,
) {
    const dashboard = useDashboard()
    const actionOpen = ref(false)
    let pressTimer: ReturnType<typeof setTimeout> | undefined
    let pressStart: {x: number; y: number} | undefined
    let suppressClick = false
    let pointerType: string | undefined

    function cancelPress() {
        clearTimeout(pressTimer)
        pressTimer = undefined
        pressStart = undefined
    }
    function selectClick(event: MouseEvent) {
        if (suppressClick) {
            suppressClick = false
        } else if (props.selectionEnabled && (props.selecting || event.shiftKey || event.ctrlKey || event.metaKey)) {
            select({shiftKey: event.shiftKey, ctrlKey: event.ctrlKey || event.metaKey})
        } else return false
        event.preventDefault()
        event.stopImmediatePropagation()
        return true
    }
    function beginPress(event: PointerEvent) {
        if (!props.compact) pointerType = event.pointerType
        suppressClick = false
        if (!props.selectionEnabled || event.button !== 0) return
        const target = event.target as HTMLElement
        if (target.closest('button, input, a, [data-metric-trigger], [data-status-gesture]') && !target.closest('[data-row-link], .list-row-link')) return
        cancelPress()
        pressStart = {x: event.clientX, y: event.clientY}
        pressTimer = setTimeout(() => {
            suppressClick = true
            actionOpen.value = false
            select({shiftKey: false, ctrlKey: false})
        }, 550)
    }
    function movePress(event: PointerEvent) {
        if (pressStart && Math.hypot(event.clientX - pressStart.x, event.clientY - pressStart.y) > 10) cancelPress()
    }
    function contextMenu(event: MouseEvent) {
        if (props.compact) return
        if (props.selecting || suppressClick || (pressTimer && pointerType === 'touch')) { event.preventDefault(); return }
        if (!dashboard?.state.actionMenus[props.row.name]?.length) return
        event.preventDefault()
        actionOpen.value = true
    }
    watch(() => props.selecting, selecting => { if (selecting) actionOpen.value = false })
    onBeforeUnmount(cancelPress)
    return {actionOpen, selectClick, beginPress, movePress, cancelPress, contextMenu}
}
