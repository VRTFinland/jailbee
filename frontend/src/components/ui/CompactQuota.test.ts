import {mount} from '@vue/test-utils'
import {describe, expect, it} from 'vitest'
import CompactQuota from './CompactQuota.vue'
import type {QuotaRow} from '../../protocol'

const now = Date.parse('2026-12-04T12:00:00Z')
const row: QuotaRow = {agent: 'codex', account: 'work', group: 'shared', repos: [], containers: ['box'], observed_at: '2026-12-04T11:57:00Z', windows: [{name: 'seven_day', used_percentage: 42, resets_at: '2026-12-10T12:00:00Z'}]}

describe('CompactQuota', () => {
    it('shows the short label with the full identifier and highlights the current account', () => {
        const wrapper = mount(CompactQuota, {props: {row: {...row, account: 'alex@example.com#12345678', display_label: 'alex', current: true}, now}})
        expect(wrapper.get('[title="alex@example.com#12345678"]').text()).toBe('alex')
        expect(wrapper.get('.compact-quota').attributes('data-current')).toBe('true')
    })
    it('labels account-scoped reported windows without inventing missing windows or models', async () => {
        const wrapper = mount(CompactQuota, {props: {row, now, action: true}})
        expect(wrapper.text()).toContain('codexwork')
        expect(wrapper.text()).toContain('7d 42%')
        expect(wrapper.text()).not.toContain('5h')
        expect(wrapper.text()).not.toContain('Unknown')
        const description = wrapper.get('button').attributes('aria-describedby')
        expect(description).toBeTruthy()
        expect(wrapper.get(`[id="${description}"]`).text()).toContain('7d 42%')
        expect(wrapper.get('[role="meter"]').attributes('aria-valuenow')).toBe('42')
        expect(wrapper.get('[role="meter"]').attributes('aria-label')).toBe('7-day quota')
        await wrapper.get('button').trigger('click')
        expect(wrapper.emitted('click')).toHaveLength(1)
        await wrapper.setProps({now: Date.parse('2026-12-11T00:00:00Z')})
        expect(wrapper.find('[role="meter"]').exists()).toBe(false)
        expect(wrapper.text()).not.toContain('7d')
        expect(wrapper.text()).toContain('No reported windows')
    })
})
