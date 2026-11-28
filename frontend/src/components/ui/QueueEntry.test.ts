import {flushPromises, mount} from '@vue/test-utils'
import {describe, expect, it} from 'vitest'
import QueueEntry from './QueueEntry.vue'

const entry = {entry_id: 1, argv: ['restart', 'alpha-one'], target: 'alpha-one', origin: 'Terminal dashboard', state: 'running', finished: false, output: 'first\nsecond\nthird\nfourth\n'}

describe('QueueEntry', () => {
    it('shows command, target, origin and tail, and follows expanded output', async () => {
        const wrapper = mount(QueueEntry, {props: {entry, originLabel: 'Terminal dashboard'}})
        expect(wrapper.text()).toContain('restart alpha-one')
        expect(wrapper.text()).toContain('From Terminal dashboard')
        expect(wrapper.get('pre').text()).not.toContain('first')
        const output = wrapper.get('pre').element
        // jsdom has no layout; supply overflow geometry and observe the scroll write.
        Object.defineProperty(output, 'scrollHeight', {configurable: true, value: 800})
        Object.defineProperty(output, 'clientHeight', {configurable: true, value: 200})
        await wrapper.get('button[aria-label="Show output for restart alpha-one"]').trigger('click')
        await flushPromises()
        expect(wrapper.get('pre').text()).toContain('first')
        expect(output.scrollTop).toBe(800)
        output.scrollTop = 0
        Object.defineProperty(output, 'scrollHeight', {configurable: true, value: 1000})
        await wrapper.setProps({entry: {...entry, output: entry.output + 'fifth\n'}})
        await flushPromises()
        expect(wrapper.get('pre').text()).toContain('fifth')
        expect(output.scrollTop).toBe(1000)
        expect(wrapper.find('button[aria-label^="Dismiss"]').exists()).toBe(false)
        await wrapper.setProps({entry: {...entry, finished: true, state: 'failed', error: 'Failed to start'}})
        expect(wrapper.text()).toContain('Failed to start')
        await wrapper.get('button[aria-label="Dismiss restart alpha-one"]').trigger('click')
        expect(wrapper.emitted('dismiss')).toHaveLength(1)
        wrapper.unmount()
    })
})
