import {mount} from '@vue/test-utils'
import {describe, expect, it} from 'vitest'
import AgentTimeline from './AgentTimeline.vue'

describe('agent timeline', () => {
    it('exposes state samples and gaps for inspection', async () => {
        const wrapper = mount(AgentTimeline, {props: {samples: [
            {at: '2026-01-01T00:00:00Z', agent_state: 'busy'},
            {at: '2026-01-01T00:00:10Z', agent_state: null},
            {at: '2026-01-01T00:00:20Z', agent_state: 'waiting'},
        ]}})
        expect(wrapper.get('[aria-label*="Agent timeline"]').attributes('aria-label')).toContain('Working')
        expect(wrapper.text()).toContain('No session')
        expect(wrapper.text()).toContain('Waiting')
        expect(wrapper.findAll('rect')).toHaveLength(1)
    })

    it('inspects samples by keyboard and opens the compact sample table', async () => {
        const wrapper = mount(AgentTimeline, {attachTo: document.body, props: {compact: true, samples: [
            {at: '2026-01-01T00:00:00Z', agent_state: 'busy'},
            {at: '2026-01-01T00:00:10Z', agent_state: 'waiting'},
            {at: '2026-01-01T00:02:00Z', agent_state: 'error'},
        ]}})
        const chart = wrapper.get('[role="button"]')
        expect(wrapper.findAll('rect')).toHaveLength(1)
        await chart.trigger('focus')
        await chart.trigger('keydown', {key: 'ArrowRight'})
        expect(wrapper.get('output').text()).toContain('Waiting')
        await chart.trigger('keydown', {key: 'Enter'})
        expect(wrapper.get('table').text()).toContain('Error')
        await chart.trigger('keydown', {key: 'Escape'})
        expect(wrapper.find('table').exists()).toBe(false)
        wrapper.unmount()
    })
})
