import {mount} from '@vue/test-utils'
import {describe, expect, it} from 'vitest'
import ContextBar from './ContextBar.vue'

const context = {context_tokens: 124000, context_window: 200000, context_level: 'ok'} as const

describe('ContextBar (bottom-panel strip)', () => {
    it('shows profile and model, or only model when profile is unknown', async () => {
        const wrapper = mount(ContextBar, {props: {context, profile: 'codex', model: 'opus'}})
        expect(wrapper.get('.runner-label').text()).toBe('codex · opus')
        expect(wrapper.get('.runner-profile').text()).toContain('codex')
        await wrapper.setProps({profile: null})
        expect(wrapper.get('.runner-label').text()).toBe('opus')
        expect(wrapper.find('.runner-profile').exists()).toBe(false)
    })
    it('draws the context fill with no text and no icon while the cache is warm', () => {
        const wrapper = mount(ContextBar, {props: {context, cache: 'warm', cacheAge: 30}})
        const bar = wrapper.get('[role="progressbar"]')
        expect(bar.attributes('aria-valuenow')).toBe('62')
        expect(bar.attributes('data-cache')).toBe('warm')
        expect(wrapper.get('.context-fill').attributes('style')).toContain('width: 62%')
        expect(wrapper.find('.cache-icon').exists()).toBe(false)
        expect(wrapper.text()).toBe('')
    })
    it('marks a cooling cache with the hourglass, a cold one with the snowflake, still without text', () => {
        const cooling = mount(ContextBar, {props: {context, cache: 'cooling', cacheAge: 250}})
        expect(cooling.get('[role="progressbar"]').attributes('data-cache')).toBe('cooling')
        expect(cooling.get('.cache-icon').text()).toBe('⧗')
        const cold = mount(ContextBar, {props: {context, cache: 'cold', cacheAge: 3900}})
        expect(cold.get('[role="progressbar"]').attributes('data-cache')).toBe('cold')
        expect(cold.get('.cache-icon').text()).toBe('❆')
        expect(cold.get('.cache-icon').attributes('aria-hidden')).toBe('true')
    })
    it('words tokens, percentage, cache state and idle time in the tooltip', async () => {
        const wrapper = mount(ContextBar, {props: {context, cache: 'cooling', cacheAge: 250}})
        const bar = wrapper.get('[role="progressbar"]')
        expect(wrapper.find('[role="tooltip"]').exists()).toBe(false)
        await bar.trigger('mouseenter')
        expect(wrapper.get('[role="tooltip"]').text()).toBe('Context 124k / 200k · 62 % · ok Cache cooling · idle 4m 10s')
        expect(bar.attributes('aria-valuetext')).toBe('Context 124k / 200k · 62 % · ok. Cache cooling, idle 4m 10s')
        await bar.trigger('mouseleave')
        expect(wrapper.find('[role="tooltip"]').exists()).toBe(false)
    })
    it('names a cold cache and its consequence, and a warm one plainly', async () => {
        const cold = mount(ContextBar, {props: {context, cache: 'cold', cacheAge: 3900}})
        await cold.get('[role="progressbar"]').trigger('focus')
        expect(cold.get('[role="tooltip"]').text()).toContain('Cache cold · idle 1h 5m')
        const warm = mount(ContextBar, {props: {context, cache: 'warm', cacheAge: 30}})
        await warm.get('[role="progressbar"]').trigger('click')
        expect(warm.get('[role="tooltip"]').text()).toContain('Cache warm')
        expect(warm.get('[role="tooltip"]').text()).not.toContain('idle')
    })
    it('still shows the context when the cache state is unknown', () => {
        const wrapper = mount(ContextBar, {props: {context}})
        expect(wrapper.get('[role="progressbar"]').attributes('data-cache')).toBeUndefined()
        expect(wrapper.find('.cache-icon').exists()).toBe(false)
    })
    it('shows a 1M session against its 1M window, not 200k', () => {
        const wrapper = mount(ContextBar, {props: {context: {context_tokens: 197412, context_window: 1000000, context_level: 'warn'}}})
        const bar = wrapper.get('[role="progressbar"]')
        expect(bar.attributes('aria-valuenow')).toBe('20')
        expect(bar.attributes('aria-valuetext')).toBe('Context 197k / 1M · 20 % · warn')
        expect(bar.attributes('data-level')).toBe('warn')
    })
    it('shows unknown usage without inventing a percentage', async () => {
        const wrapper = mount(ContextBar, {props: {context: null}})
        expect(wrapper.text()).toContain('—')
        expect(wrapper.find('[role="progressbar"]').exists()).toBe(false)
        expect(wrapper.get('[role="img"]').attributes('aria-label')).toBe('Context usage unknown')
        await wrapper.setProps({context: {context_tokens: 100, context_window: null, context_level: 'ok'}})
        expect(wrapper.find('[role="progressbar"]').exists()).toBe(false)
        await wrapper.setProps({context})
        expect(wrapper.find('button').exists()).toBe(false)
    })
})
