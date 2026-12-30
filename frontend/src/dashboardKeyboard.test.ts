import {afterEach, describe, expect, it, vi} from 'vitest'
import {createGridMover, handleDashboardKey, neighbour, type Box} from './dashboardKeyboard'

afterEach(() => { document.body.innerHTML = '' })
function press(key: string, extra: KeyboardEventInit = {}, target: HTMLElement = document.body) {
    const event = new KeyboardEvent('keydown', {key, bubbles: true, cancelable: true, ...extra})
    const menu = vi.fn(), help = vi.fn()
    target.dispatchEvent(event)
    handleDashboardKey(event, {menu, help})
    return {event, menu, help}
}
describe('dashboard keyboard', () => {
    it('opens the context menu with either platform chord and suppresses browser search', () => {
        for (const modifier of [{ctrlKey: true}, {metaKey: true}]) {
            const {event, menu} = press('k', modifier)
            expect(menu).toHaveBeenCalledOnce()
            expect(event.defaultPrevented).toBe(true)
        }
        expect(press('?').help).toHaveBeenCalledOnce()
    })
    it('leaves dashboard shortcuts alone when an overlay is open elsewhere', () => {
        document.body.innerHTML = '<button>Outside</button><div role="dialog"></div>'
        const outside = document.querySelector('button')!
        outside.focus()
        const {event, menu} = press('k', {ctrlKey: true}, outside)
        expect(event.defaultPrevented).toBe(false)
        expect(menu).not.toHaveBeenCalled()
    })
    it('opens the context menu from a draft', () => {
        document.body.innerHTML = '<textarea></textarea>'
        const draft = document.querySelector('textarea')!
        draft.focus()
        const {event, menu} = press('k', {ctrlKey: true}, draft)
        expect(menu).toHaveBeenCalledOnce()
        expect(event.defaultPrevented).toBe(true)
    })
    it('does not steal text, dialog, menu or already-handled keys', () => {
        for (const html of ['<input>', '<textarea></textarea>', '<div contenteditable="true"><span></span></div>', '<div role="dialog"><button></button></div>', '<div role="menu"><button></button></div>']) {
            document.body.innerHTML = html
            const target = document.body.querySelector<HTMLElement>('span, input, textarea, button')!
            target.focus()
            for (const key of ['?', 'j', 'Enter']) {
                const {event, menu, help} = press(key, {}, target)
                expect(menu).not.toHaveBeenCalled()
                expect(help).not.toHaveBeenCalled()
                expect(event.defaultPrevented).toBe(false)
            }
        }
    })
})

/** Boxes of 100x50 with gaps of 10, placed by column and row. */
const cell = (column: number, row: number, top = 0): Box => ({left: column * 110, right: column * 110 + 100, top: top + row * 60, bottom: top + row * 60 + 50})
describe('card grid movement', () => {
    // Three columns: a full row, a short last row; then a heading and another repository.
    const heading: Box = {left: 0, right: 320, top: 130, bottom: 160}
    const boxes = [cell(0, 0), cell(1, 0), cell(2, 0), cell(0, 1), heading, cell(0, 0, 170), cell(1, 0, 170), cell(2, 0, 170)]
    const from = (index: number, key: string, x = (boxes[index].left + boxes[index].right) / 2) => neighbour(boxes, index, key, x)

    it('keeps Left and Right inside the row and stops at its ends', () => {
        expect(from(0, 'ArrowRight')).toBe(1)
        expect(from(2, 'ArrowLeft')).toBe(1)
        expect(from(2, 'ArrowRight')).toBe(2)
        expect(from(3, 'ArrowLeft')).toBe(3)
        expect(from(3, 'ArrowRight')).toBe(3)
        expect(from(4, 'ArrowRight')).toBe(4)
    })

    it('goes to the nearest row up and down, to its nearest card where the row is short', () => {
        expect(from(0, 'ArrowDown')).toBe(3)
        expect(from(1, 'ArrowDown')).toBe(3)
        expect(from(2, 'ArrowDown')).toBe(3)
        expect(from(3, 'ArrowDown')).toBe(4)
        expect(from(4, 'ArrowUp')).toBe(3)
        expect(from(5, 'ArrowDown')).toBe(5)
        expect(from(1, 'ArrowUp')).toBe(1)
    })

    function stops() {
        return boxes.map((box, index) => {
            const element = document.createElement('div')
            element.id = String(index)
            element.getBoundingClientRect = () => ({...box}) as DOMRect
            return element
        })
    }
    function walk(keys: string[], start: number | null) {
        const all = stops(), move = createGridMover()
        let at: HTMLElement | null = start === null ? null : all[start]
        return keys.map(key => { at = move(all, at, key) ?? at; return Number(at?.id) })
    }

    it('keeps the column across a short row and a heading until a sideways move', () => {
        expect(walk(['ArrowDown', 'ArrowDown', 'ArrowDown'], 2)).toEqual([3, 4, 7])
        expect(walk(['ArrowUp', 'ArrowUp', 'ArrowUp', 'ArrowUp'], 6)).toEqual([4, 3, 1, 1])
        expect(walk(['ArrowDown', 'ArrowDown', 'ArrowDown', 'ArrowLeft', 'ArrowUp', 'ArrowUp', 'ArrowUp'], 2)).toEqual([3, 4, 7, 6, 4, 3, 1])
    })

    it('moves j and k in reading order and starts at either end without a focused stop', () => {
        expect(walk(['j', 'j', 'j', 'j', 'k'], 1)).toEqual([2, 3, 4, 5, 4])
        expect(walk(['k'], 0)).toEqual([0])
        expect(walk(['j'], 7)).toEqual([7])
        expect(walk(['j'], null)).toEqual([0])
        expect(walk(['ArrowUp'], null)).toEqual([7])
        expect(createGridMover()(stops(), null, 'x')).toBeUndefined()
        expect(createGridMover()([], null, 'j')).toBeUndefined()
    })
})
