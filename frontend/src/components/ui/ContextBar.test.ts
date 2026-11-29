import {mount} from '@vue/test-utils'
import {describe, expect, it} from 'vitest'
import ContextBar from './ContextBar.vue'

describe('ContextBar', () => {
    it('provides a native keyboard-operable detail trigger as well as the thin progress bar', async () => {
        const wrapper = mount(ContextBar, {props: {context: {context_tokens: 124000, context_window: 200000, context_level: 'ok'}}})
        const trigger = wrapper.get('button[aria-label="Context usage details"]')
        await trigger.trigger('click')
        expect(wrapper.get('[role="tooltip"]').text()).toBe('Context 124k / 200k · 62 % · ok')
        expect(trigger.attributes('aria-describedby')).toBe(wrapper.get('[role="tooltip"]').attributes('id'))
        await trigger.trigger('keydown', {key: 'Escape'})
        expect(wrapper.find('[role="tooltip"]').exists()).toBe(false)
    })
    it('shows a 1M session against its 1M window, not 200k', async () => {
        const wrapper = mount(ContextBar, {props: {context: {context_tokens: 197412, context_window: 1000000, context_level: 'warn'}}})
        const bar = wrapper.get('[role="progressbar"]')
        expect(bar.attributes('aria-valuenow')).toBe('20')
        expect(bar.attributes('aria-valuetext')).toBe('Context 197k / 1M · 20 % · warn')
        expect(wrapper.get('.context-fill').attributes('style')).toContain('width: 20%')
    })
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
