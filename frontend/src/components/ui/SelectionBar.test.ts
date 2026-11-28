import {mount} from '@vue/test-utils'
import {expect, it} from 'vitest'
import SelectionBar from './SelectionBar.vue'

it('shows count, server verbs and emits selection or close without adding confirmations', async () => {
    const wrapper = mount(SelectionBar, {props: {count: 2, actions: [{verb: 'stop', label: 'Stop'}, {verb: 'destroy', label: 'Destroy…', danger: true}]}})
    expect(wrapper.get('[role="toolbar"]').attributes('aria-label')).toBe('Selected containers')
    expect(wrapper.text()).toContain('2 selected')
    await wrapper.get('button[data-variant="danger"]').trigger('click')
    expect(wrapper.emitted('select')).toEqual([['destroy']])
    await wrapper.get('button[aria-label="Close selection"]').trigger('click')
    expect(wrapper.emitted('close')).toHaveLength(1)
    await wrapper.setProps({count: 0, actions: []})
    expect(wrapper.text()).toContain('0 selected')
    expect(wrapper.text()).toContain('No shared actions')
    wrapper.unmount()
})
