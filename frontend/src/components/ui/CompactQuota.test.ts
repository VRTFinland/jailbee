import {mount} from '@vue/test-utils'
import {describe, expect, it} from 'vitest'
import CompactQuota from './CompactQuota.vue'
import type {QuotaRow} from '../../protocol'

const now = Date.parse('2026-12-04T12:00:00Z')
const row: QuotaRow = {agent: 'codex', account: 'work', display_label: 'work', group: 'shared', repos: [], containers: ['box'], observed_at: '2026-12-04T11:57:00Z', windows: [{name: 'seven_day', used_percentage: 42, resets_at: '2026-12-10T12:00:00Z'}]}

describe('CompactQuota', () => {
    it('shows the short label with the full identifier and highlights the current account', () => {
        const wrapper = mount(CompactQuota, {props: {row: {...row, account: 'alex@example.com#12345678', display_label: 'alex', current: true}, showAccount: true, now}})
        expect(wrapper.get('[title="alex@example.com#12345678"]').text()).toBe('alex')
        expect(wrapper.get('[aria-current="true"]').text()).toContain('alex')
        const other = mount(CompactQuota, {props: {row, now}})
        expect(other.find('[aria-current]').exists()).toBe(false)
    })
    it.each([[90, 42], [42, 90], [42, 42]])('overlays the percentage in both quota bars (%s, %s)', (fiveHour, sevenDay) => {
        const wrapper = mount(CompactQuota, {props: {row: {...row, windows: [{name: 'five_hour', used_percentage: fiveHour, resets_at: '2026-12-10T12:00:00Z'}, {name: 'seven_day', used_percentage: sevenDay, resets_at: '2026-12-10T12:00:00Z'}]}, now}})
        const meters = wrapper.findAll('[role="meter"]')
        expect(meters).toHaveLength(2)
        for (const [index, [name, short, value]] of [['codex 5-hour quota', '5h', fiveHour], ['codex 7-day quota', '7d', sevenDay]].entries()) {
            const meter = meters[index]!
            expect(meter.attributes('aria-label')).toBe(name)
            expect(meter.attributes('aria-valuenow')).toBe(String(value))
            expect(meter.get('[aria-hidden=true]').attributes('style')).toContain(`width: ${value}%`)
            expect(meter.text()).toBe(`${short} ${value}%${Number(value) >= 90 ? ' · High' : ''}`)
        }
    })
    it('keeps an unreported weekly window unknown and ignores expired high usage', () => {
        const fiveHour = {name: 'five_hour', used_percentage: 95, resets_at: '2026-12-10T12:00:00Z'}
        const wrapper = mount(CompactQuota, {props: {row: {...row, windows: [fiveHour]}, now}})
        expect(wrapper.find('[aria-label="codex 7-day quota"]').exists()).toBe(false)
        expect(wrapper.text()).toContain('7d —')
        expect(wrapper.text()).toContain('5h 95% · High')
        const expired = mount(CompactQuota, {props: {row: {...row, windows: [{...fiveHour, resets_at: '2026-12-04T11:00:00Z'}, ...row.windows]}, now}})
        expect(expired.get('[role="meter"]').attributes('aria-valuenow')).toBe('42')
        expect(expired.find('[data-high]').exists()).toBe(false)
        expect(expired.text()).not.toContain('High')
    })
    it('labels account-scoped reported windows without inventing missing windows or models', async () => {
        const wrapper = mount(CompactQuota, {props: {row, now, action: true}})
        expect(wrapper.text()).toContain('codex')
        expect(wrapper.text()).not.toContain('work')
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
