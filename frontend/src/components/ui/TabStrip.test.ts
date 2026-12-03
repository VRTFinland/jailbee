import {mount} from '@vue/test-utils'
import {expect, it} from 'vitest'
import TabStrip from './TabStrip.vue'

it('names counted tabs and selects with pointer and arrow keys', async () => {
    const wrapper = mount(TabStrip, {props: {label: 'Outbox tabs', modelValue: 'pending', tabs: [{value: 'pending', label: 'Pending', count: 4}, {value: 'sent', label: 'Sent', count: 2}]}})
    expect(wrapper.get('[role="tablist"]').attributes('aria-label')).toBe('Outbox tabs')
    const tabs = wrapper.findAll('[role="tab"]')
    expect(tabs[0]!.text()).toBe('Pending (4)')
    expect(tabs[0]!.attributes('aria-selected')).toBe('true')
    expect(tabs[1]!.attributes('tabindex')).toBe('-1')
    await tabs[1]!.trigger('click')
    expect(wrapper.emitted('update:modelValue')?.[0]).toEqual(['sent'])
    await tabs[1]!.trigger('keydown', {key: 'Home'})
    expect(wrapper.emitted('update:modelValue')?.[1]).toEqual(['pending'])
    await tabs[0]!.trigger('keydown', {key: 'ArrowRight'})
    expect(wrapper.emitted('update:modelValue')?.[2]).toEqual(['sent'])
})
