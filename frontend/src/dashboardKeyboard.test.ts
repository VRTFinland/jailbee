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
    it('moves over repository headings with the cards and yields Enter to the list while rows are marked', async () => {
        document.body.innerHTML = '<h2 data-repo-heading="alpha" tabindex="-1"><button aria-label="Actions for repository alpha"></button></h2><li data-container="one"><button aria-label="Actions for one"></button></li>'
        const opened = vi.fn()
        document.querySelector('button')!.addEventListener('click', opened)
        const move = createCardFocus(document.body)
        move('j')
        expect(document.activeElement?.getAttribute('data-repo-heading')).toBe('alpha')
        move('j')
        expect(document.activeElement?.getAttribute('data-container')).toBe('one')
        move('k')
        expect(move('Enter')).toBe(true)
        await vi.waitFor(() => expect(opened).toHaveBeenCalledOnce())
        const bar = document.createElement('div')
        bar.setAttribute('data-bulk-selection', '')
        document.body.append(bar)
        expect(move('Enter')).toBe(false)
    })
    it('leaves Enter, Escape, horizontal arrows and a menu trigger\'s arrows to card descendants', async () => {
        document.body.innerHTML = '<li data-container="one" tabindex="0"><a href="#one">One</a><button aria-label="Actions for one" aria-haspopup="menu">Actions</button></li><li data-container="two"></li>'
        const move = createCardFocus(document.body)
        const trigger = document.querySelector('button')!
        const clicked = vi.fn()
        trigger.addEventListener('click', clicked)
        for (const target of [document.querySelector('a')!, trigger]) {
            target.focus()
            for (const key of target === trigger ? ['Enter', 'ArrowDown', 'Escape'] : ['Enter', 'Escape', 'ArrowRight', 'ArrowLeft']) {
                const event = new KeyboardEvent('keydown', {key, bubbles: true, cancelable: true})
                target.dispatchEvent(event)
                handleDashboardKey(event, {menu: vi.fn(), help: vi.fn(), move})
                expect(event.defaultPrevented).toBe(false)
            }
        }
        await new Promise(resolve => requestAnimationFrame(resolve))
        expect(clicked).not.toHaveBeenCalled()
    })
    it('moves to the next card with an arrow from a focused card descendant', () => {
        document.body.innerHTML = '<li data-container="one" tabindex="0"><a href="#one">One</a><button>Part</button></li><li data-container="two" tabindex="-1"><a href="#two">Two</a></li>'
        const move = createCardFocus(document.body)
        for (const target of document.querySelectorAll<HTMLElement>('[data-container="one"] a, [data-container="one"] button')) {
            target.focus()
            const event = new KeyboardEvent('keydown', {key: 'ArrowDown', bubbles: true, cancelable: true})
            target.dispatchEvent(event)
            handleDashboardKey(event, {menu: vi.fn(), help: vi.fn(), move})
            expect(event.defaultPrevented).toBe(true)
            expect(document.activeElement?.getAttribute('data-container')).toBe('two')
        }
    })
    it('moves on from the focused card even when another card carries the keyboard focus mark', () => {
        document.body.innerHTML = '<li data-container="one" tabindex="0" data-keyboard-focus><a href="#one">One</a></li><li data-container="two" tabindex="-1"><a href="#two">Two</a></li><li data-container="three" tabindex="-1"><a href="#three">Three</a></li>'
        const move = createCardFocus(document.body)
        document.querySelector<HTMLElement>('[data-container="two"] a')!.focus()
        const event = new KeyboardEvent('keydown', {key: 'ArrowDown', bubbles: true, cancelable: true})
        document.activeElement!.dispatchEvent(event)
        handleDashboardKey(event, {menu: vi.fn(), help: vi.fn(), move})
        expect(document.activeElement?.getAttribute('data-container')).toBe('three')
    })
    it('does not add a delayed click to native trigger activation', async () => {
        document.body.innerHTML = '<li data-container="one" tabindex="0"><button aria-label="Actions for one">Actions</button></li>'
        const trigger = document.querySelector('button')!
        const clicked = vi.fn()
        trigger.addEventListener('click', clicked)
        trigger.focus()
        const event = new KeyboardEvent('keydown', {key: 'Enter', bubbles: true, cancelable: true})
        trigger.dispatchEvent(event)
        handleDashboardKey(event, {menu: vi.fn(), help: vi.fn(), move: createCardFocus(document.body)})
        if (!event.defaultPrevented) trigger.click()
        await new Promise(resolve => requestAnimationFrame(resolve))
        expect(clicked).toHaveBeenCalledOnce()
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
