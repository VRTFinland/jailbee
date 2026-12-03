import {mount} from '@vue/test-utils'
import {describe, expect, it} from 'vitest'
import NotificationRowControls from './NotificationRowControls.vue'

describe('Notification row controls', () => {
    it('offers a sole action directly, without a menu or an empty dismiss slot', async () => {
        const row = mount(NotificationRowControls, {props: {title: 'Build', items: [{value: 'log', label: 'Show log', icon: 'article'}], dismissable: false}})
        const button = row.get('button[aria-label="Show log: Build"]')
        expect(button.text()).toBe('')
        expect(button.attributes('title')).toBe('Show log: Build')
        expect(button.find('svg').exists()).toBe(true)
        expect(row.find('[aria-haspopup="menu"]').exists()).toBe(false)
        expect(row.find('.row-slot').exists()).toBe(false)
        await button.trigger('click')
        expect(row.emitted('select')).toEqual([['log']])
    })

    it('keeps disabled actions inert and dismiss after the action', async () => {
        const row = mount(NotificationRowControls, {props: {title: 'Build', items: [{value: 'open', label: 'Open', disabled: true}], dismissable: true}})
        const buttons = row.findAll('button')
        expect(buttons.map(button => button.attributes('aria-label'))).toEqual(['Open: Build', 'Dismiss Build'])
        expect(buttons.every(button => button.text() === '')).toBe(true)
        expect(buttons[0].attributes('disabled')).toBeDefined()
        await buttons[0].trigger('click')
        expect(row.emitted('select')).toBeUndefined()
        await buttons[1].trigger('click')
        expect(row.emitted('dismiss')).toEqual([[]])
    })

    it('keeps multiple actions in their existing menu order', async () => {
        const row = mount(NotificationRowControls, {attachTo: document.body, props: {title: 'Build', items: [
            {value: 'answer', label: 'Answer', icon: 'chat'}, {value: 'log', label: 'Show log', icon: 'article'},
        ], dismissable: true}})
        await row.get('[aria-label="Actions for Build"]').trigger('click')
        const items = [...document.querySelectorAll('[role="menuitem"]')]
        expect(items.map(item => item.textContent?.trim())).toEqual(['Answer', 'Show log'])
        ;(items[1] as HTMLElement).click()
        expect(row.emitted('select')).toEqual([['log']])
        row.unmount()
    })
})
