import {afterEach, describe, expect, it, vi} from 'vitest'
import {createCardFocus, handleDashboardKey} from './dashboardKeyboard'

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
    it('moves cards in DOM visual order across groups and opens the focused menu', async () => {
        document.body.innerHTML = '<section><li data-container="one"><a href="#one">One</a><button aria-label="Actions for one"></button></li></section><section><ul><li data-container="two"><a href="#two">Two</a><button aria-label="Actions for two"></button></li></ul></section>'
        const actions = document.querySelectorAll('button')
        const activated = vi.fn()
        actions[1].addEventListener('click', activated)
        const move = createCardFocus(document.body)
        expect(move('j')).toBe(true)
        expect(document.activeElement?.closest('[data-container]')?.getAttribute('data-container')).toBe('one')
        move('ArrowDown')
        expect(document.activeElement?.closest('[data-container]')?.getAttribute('data-container')).toBe('two')
        move('Enter')
        await vi.waitFor(() => expect(activated).toHaveBeenCalledOnce())
        move('k')
        expect(document.activeElement?.closest('[data-container]')?.getAttribute('data-container')).toBe('one')
        move('Escape')
        expect(document.activeElement?.closest('[data-container]')).toBeNull()
    })
    it('does not steal text, dialog, menu or already-handled keys', () => {
        for (const html of ['<input>', '<textarea></textarea>', '<div contenteditable="true"><span></span></div>', '<div role="dialog"><button></button></div>', '<div role="menu"><button></button></div>']) {
            document.body.innerHTML = html
            const target = document.body.querySelector<HTMLElement>('span, input, textarea, button')!
            target.focus()
            for (const key of ['k', '?', 'j', 'Enter']) {
                const {event, menu, help} = press(key, {ctrlKey: key === 'k'}, target)
                expect(menu).not.toHaveBeenCalled()
                expect(help).not.toHaveBeenCalled()
                expect(event.defaultPrevented).toBe(false)
            }
        }
    })
})
