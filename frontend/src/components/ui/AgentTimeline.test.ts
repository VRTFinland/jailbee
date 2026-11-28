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
    })
})
