import {onBeforeUnmount, ref, watch} from 'vue'
import {useDashboard} from '../dashboard'

export interface RowSelectionGesture {shiftKey: boolean; ctrlKey: boolean}

/** Selection and context actions have the same pointer semantics on cards and table rows. */
export function useContainerRowGestures(
    props: {row: {name: string}; selectionEnabled?: boolean; selecting?: boolean},
    select: (gesture: RowSelectionGesture) => void,
    /** `pointerMenu`: a table row, whose menu opens at the pointer. `pressMenu`: where nothing can be marked, a touch long press opens the menu. */
    {pointerMenu = false, pressMenu = false}: {pointerMenu?: boolean; pressMenu?: boolean} = {},
) {
    const dashboard = useDashboard()
    const actionOpen = ref(false)
    const actionPoint = ref<{x: number; y: number}>()
    watch(actionOpen, value => { if (!value) actionPoint.value = undefined }, {flush: 'sync'})
    let pressTimer: ReturnType<typeof setTimeout> | undefined
    let pressStart: {x: number; y: number} | undefined
    let suppressClick = false
    let pointerType: string | undefined

    const hasMenu = () => !!dashboard?.state.actionMenus[props.row.name]?.length
    function cancelPress() {
        clearTimeout(pressTimer)
        pressTimer = undefined
        pressStart = undefined
    }
    function selectClick(event: MouseEvent) {
        if (suppressClick) {
            suppressClick = false
        } else if (props.selectionEnabled && props.selecting && !pointerMenu) {
            // While cards are being marked every click marks, modified ones on a link included.
            select({shiftKey: event.shiftKey, ctrlKey: event.ctrlKey || event.metaKey})
        } else if ((event.shiftKey || event.ctrlKey || event.metaKey || event.altKey) && (event.target as Element | null)?.closest?.('a[href]')) {
            // Modified link clicks keep native behaviour (new tab, window, download); never claim the click.
            return false
        } else if (props.selectionEnabled && (props.selecting || event.shiftKey || event.ctrlKey || event.metaKey)) {
            select({shiftKey: event.shiftKey, ctrlKey: event.ctrlKey || event.metaKey})
        } else return false
        event.preventDefault()
        event.stopImmediatePropagation()
        return true
    }
    function beginPress(event: PointerEvent) {
        pointerType = event.pointerType
        suppressClick = false
        const opensMenu = pressMenu && !props.selectionEnabled && event.pointerType === 'touch' && hasMenu()
        if ((!props.selectionEnabled && !opensMenu) || event.button !== 0) return
        const target = event.target as HTMLElement
        const touchCell = pointerMenu && event.pointerType === 'touch' && target.closest('td:not(.actions-cell)')
            && !target.closest('input, [data-metric-trigger]')
        if (!touchCell && target.closest('button, input, a, [data-metric-trigger], [data-status-gesture], [data-card-target]')
            && !target.closest('[data-row-link], .list-row-link')) return
        cancelPress()
        pressStart = {x: event.clientX, y: event.clientY}
        pressTimer = setTimeout(() => {
            suppressClick = true
            actionOpen.value = opensMenu
            if (!opensMenu) select({shiftKey: false, ctrlKey: false})
        }, 550)
    }
    function movePress(event: PointerEvent) {
        if (pressStart && Math.hypot(event.clientX - pressStart.x, event.clientY - pressStart.y) > 10) cancelPress()
    }
    function contextMenu(event: MouseEvent) {
        // Keyboard context-menu events have no pointer button, even after a touch tap.
        const type = 'pointerType' in event ? event.pointerType : pointerType
        const touch = event.button !== -1 && type === 'touch'
        if (props.selecting || suppressClick || (touch && (pointerMenu || pressTimer))) { event.preventDefault(); return }
        if (!hasMenu()) return
        event.preventDefault()
        if (pointerMenu && event.button === 2 && !touch) {
            actionPoint.value = {x: event.clientX, y: event.clientY}
        } else actionPoint.value = undefined
        actionOpen.value = true
    }
    watch(() => props.selecting, selecting => { if (selecting) actionOpen.value = false })
    // A card that now stands for another container ends what was aimed at the old one.
    watch(() => props.row.name, () => { cancelPress(); suppressClick = false; actionOpen.value = false }, {flush: 'sync'})
    onBeforeUnmount(cancelPress)
    return {actionOpen, actionPoint, selectClick, beginPress, movePress, cancelPress, contextMenu}
}
