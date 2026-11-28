import {mount} from '@vue/test-utils'
import {describe, expect, it} from 'vitest'
import ContextBar from './ContextBar.vue'

describe('ContextBar', () => {
    it('hides missing or unknown usage', async () => {
        const wrapper = mount(ContextBar, {props: {context: null}})
        expect(wrapper.find('[role="progressbar"]').exists()).toBe(false)
        await wrapper.setProps({context: {context_tokens: 100, context_window: null, context_level: 'ok'}})
        expect(wrapper.find('[role="progressbar"]').exists()).toBe(false)
    })
    it.each(['ok', 'warn', 'high'] as const)('exposes %s usage and tooltip on hover, focus and tap', async level => {
        const wrapper = mount(ContextBar, {props: {context: {context_tokens: 124000, context_window: 200000, context_level: level}}})
        const bar = wrapper.get('[role="progressbar"]')
        expect(bar.attributes('aria-valuenow')).toBe('62')
        expect(bar.attributes('data-level')).toBe(level)
        for (const event of ['mouseenter', 'focus', 'click']) {
            await bar.trigger(event)
            expect(wrapper.get('[role="tooltip"]').text()).toContain(`Context 124k / 200k · 62 % · ${level}`)
            await bar.trigger(event === 'mouseenter' ? 'mouseleave' : event === 'focus' ? 'blur' : 'click')
        }
    })
})
