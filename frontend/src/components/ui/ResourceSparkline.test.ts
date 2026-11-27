import {mount} from '@vue/test-utils'
import {describe, expect, it} from 'vitest'
import ResourceSparkline from './ResourceSparkline.vue'

describe('resource history', () => {
    it('keeps unknown samples and timestamps accessible and exposes keyboard inspection', async () => {
        const plot = mount(ResourceSparkline, {props: {label: 'CPU', unit: '%', value: 380, limit: 400,
            samples: [{at: '2026-11-27T12:00:00Z', value: 80}, {at: '2026-11-27T12:00:20Z', value: null}, {at: '2026-11-27T12:00:40Z', value: 380}],
        }})
        expect(plot.get('figcaption').text()).toBe('CPU: 380 % · limit 400 %')
        expect(plot.findAll('tbody tr').map(row => row.text())).toEqual([
            '2026-11-27T12:00:00Z80 %', '2026-11-27T12:00:20Zunknown', '2026-11-27T12:00:40Z380 %',
        ])
        await plot.get('[role="img"]').trigger('focus')
        expect(plot.get('output').text()).toContain('80 %')
        await plot.get('[role="img"]').trigger('keydown', {key: 'ArrowRight'})
        expect(plot.get('output').text()).toContain('unknown')
        await plot.get('[role="img"]').trigger('keydown', {key: 'ArrowRight'})
        expect(plot.get('output').text()).toContain('380 %')
    })
})
