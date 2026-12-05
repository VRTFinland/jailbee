import {mount} from '@vue/test-utils'
import {describe, expect, it} from 'vitest'
import QuotaRow from './QuotaRow.vue'
import type {QuotaRow as Quota} from '../../protocol'

const row: Quota = {agent: 'claude', account: 'work', display_label: 'work', group: 'shared', repos: [], containers: ['box'], observed_at: '2026-01-01T00:00:00Z', windows: [{name: 'five_hour', used_percentage: 90, resets_at: '2099-01-01T00:00:00Z'}, {name: 'seven_day', used_percentage: 12, resets_at: '2000-01-01T00:00:00Z'}]}
describe('QuotaRow', () => {
    it('uses the supplied observation clock for reproducible gallery samples', () => {
        const wrapper = mount(QuotaRow, {props: {row: {...row, observed_at: '2026-12-03T00:00:00Z'}, now: Date.parse('2026-12-03T00:05:00Z')}})
        expect(wrapper.text()).toContain('Observed 5m ago')
        wrapper.unmount()
    })
    it('shows known and expired windows and opens accounts', async () => {
        const wrapper = mount(QuotaRow, {props: {row, action: true}})
        expect(wrapper.get('button').attributes('aria-label')).toBe('Quota for claude work')
        expect(wrapper.text()).toContain('90%')
        expect(wrapper.text()).toContain('Unknown')
        expect(wrapper.text()).not.toContain('12%')
        expect(wrapper.find('[title^="Resets"]').exists()).toBe(true)
        await wrapper.get('button').trigger('click')
        expect(wrapper.emitted('click')).toHaveLength(1)
    })
})
