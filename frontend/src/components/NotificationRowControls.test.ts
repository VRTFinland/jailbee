import {mount} from '@vue/test-utils'
import {describe, expect, it} from 'vitest'
import NotificationRowControls from './NotificationRowControls.vue'

describe('Notification row controls', () => {
    it('offers a sole action directly, without a menu or an empty dismiss slot', async () => {
        const row = mount(NotificationRowControls, {props: {title: 'Build', items: [{value: 'log', label: 'Show log', icon: 'article'}], dismissable: false}})
        const button = row.get('button[aria-label="Show log: Build"]')
        expect(button.text()).toContain('Show log')
        expect(row.find('[aria-haspopup="menu"]').exists()).toBe(false)
        expect(row.find('.row-slot').exists()).toBe(false)
        await button.trigger('click')
        expect(row.emitted('select')).toEqual([['log']])
    })
})
