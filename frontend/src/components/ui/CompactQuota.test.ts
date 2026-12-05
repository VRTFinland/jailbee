import {mount} from '@vue/test-utils'
import {describe, expect, it} from 'vitest'
import CompactQuota from './CompactQuota.vue'
import type {QuotaRow} from '../../protocol'

const now = Date.parse('2026-12-04T12:00:00Z')
const row: QuotaRow = {agent: 'codex', account: 'work', display_label: 'work', group: 'shared', repos: [], containers: ['box'], observed_at: '2026-12-04T11:57:00Z', windows: [{name: 'seven_day', used_percentage: 42, resets_at: '2026-12-10T12:00:00Z'}]}

describe('CompactQuota', () => {
    it('shows the short label with the full identifier and highlights the current account', () => {
        const wrapper = mount(CompactQuota, {props: {row: {...row, account: 'alex@example.com#12345678', display_label: 'alex', current: true}, now}})
        expect(wrapper.get('[title="alex@example.com#12345678"]').text()).toBe('alex')
        expect(wrapper.get('[aria-current="true"]').text()).toContain('alex')
        const other = mount(CompactQuota, {props: {row, now}})
        expect(other.find('[aria-current]').exists()).toBe(false)
    })
    it.each([[95, 42], [42, 95], [42, 42]])('meters the weekly window and warns for either window (%s, %s)', (fiveHour, sevenDay) => {
        const wrapper = mount(CompactQuota, {props: {row: {...row, windows: [{name: 'five_hour', used_percentage: fiveHour, resets_at: '2026-12-10T12:00:00Z'}, {name: 'seven_day', used_percentage: sevenDay, resets_at: '2026-12-10T12:00:00Z'}]}, now}})
        const meters = wrapper.findAll('[role="meter"]')
        expect(meters).toHaveLength(1)
        expect(meters[0]!.attributes('aria-label')).toBe('7-day quota')
        expect(meters[0]!.attributes('aria-valuenow')).toBe(String(sevenDay))
        expect(meters[0]!.get('.compact-fill').attributes('style')).toContain(`width: ${sevenDay}%`)
        expect(meters[0]!.get('.compact-fill').attributes('data-high')).toBe(fiveHour >= 90 || sevenDay >= 90 ? 'true' : undefined)
        expect(wrapper.text()).toContain(`5h ${fiveHour}%${fiveHour >= 90 ? ' · High' : ''}`)
        expect(wrapper.text()).toContain(`7d ${sevenDay}%${sevenDay >= 90 ? ' · High' : ''}`)
    })
    it('keeps an unreported weekly window unknown and ignores expired high usage', () => {
        const fiveHour = {name: 'five_hour', used_percentage: 95, resets_at: '2026-12-10T12:00:00Z'}
        const wrapper = mount(CompactQuota, {props: {row: {...row, windows: [fiveHour]}, now}})
        expect(wrapper.find('[role="meter"]').exists()).toBe(false)
        expect(wrapper.text()).toContain('7d —')
        expect(wrapper.text()).toContain('5h 95% · High')
        const expired = mount(CompactQuota, {props: {row: {...row, windows: [{...fiveHour, resets_at: '2026-12-04T11:00:00Z'}, ...row.windows]}, now}})
        expect(expired.get('[role="meter"]').attributes('aria-valuenow')).toBe('42')
        expect(expired.find('[data-high]').exists()).toBe(false)
        expect(expired.text()).not.toContain('High')
    })
    it('labels account-scoped reported windows without inventing missing windows or models', async () => {
        const wrapper = mount(CompactQuota, {props: {row, now, action: true}})
        expect(wrapper.text()).toContain('codexwork')
        expect(wrapper.text()).toContain('7d 42%')
        expect(wrapper.text()).toContain('5h —')
        expect(wrapper.text()).not.toContain('Unknown')
        const description = wrapper.get('button').attributes('aria-describedby')
        expect(description).toBeTruthy()
        expect(wrapper.get(`[id="${description}"]`).text()).toContain('7d 42%')
        expect(wrapper.get('[role="meter"]').attributes('aria-valuenow')).toBe('42')
        await wrapper.get('button').trigger('click')
        expect(wrapper.emitted('click')).toHaveLength(1)
        await wrapper.setProps({now: Date.parse('2026-12-11T00:00:00Z')})
        expect(wrapper.find('[role="meter"]').exists()).toBe(false)
        expect(wrapper.text()).toContain('7d —')
    })
})
