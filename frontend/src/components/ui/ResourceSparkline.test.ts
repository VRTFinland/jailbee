import {mount} from '@vue/test-utils'
import {describe, expect, it} from 'vitest'
import ResourceSparkline from './ResourceSparkline.vue'

describe('resource history', () => {
    it('keeps the full-size sample table open on an outside press', async () => {
        const plot = mount(ResourceSparkline, {attachTo: document.body, props: {label: 'CPU', unit: '%', value: 1, limit: 100, samples: [{at: '2026-11-27T12:00:00Z', value: 1}]}})
        ;(plot.get('details').element as HTMLDetailsElement).open = true
        await plot.get('details').trigger('toggle')
        document.body.dispatchEvent(new Event('pointerdown', {bubbles: true}))
        await plot.vm.$nextTick()
        expect(plot.find('table').exists()).toBe(true)
        plot.unmount()
    })
    it('does not announce shifted samples until inspection changes', async () => {
        const samples = Array.from({length: 32}, (_, i) => ({at: new Date(1764244800000 + i * 1000).toISOString(), value: i}))
        const plot = mount(ResourceSparkline, {props: {label: 'CPU', unit: '%', value: 1, limit: 100, compact: true, samples}})
        await plot.get('svg').trigger('focus')
        const before = plot.get('output').text()
        await plot.setProps({samples: [...samples.slice(1), {at: '2026-11-27T12:01:00Z', value: 32}]})
        expect(plot.get('output').text()).toBe(before)
    })
    it('keeps null gaps in compact history', async () => {
        const plot = mount(ResourceSparkline, {props: {label: 'CPU', unit: '%', value: 30, limit: 100, compact: true,
            samples: [{at: '2026-11-27T12:00:00Z', value: 10}, {at: '2026-11-27T12:00:20Z', value: 20}, {at: '2026-11-27T12:00:40Z', value: null}, {at: '2026-11-27T12:01:00Z', value: 30}],
        }})
        expect(plot.findAll('path')).toHaveLength(2)
        expect(plot.findAll('path')[0].attributes('d')).toContain(' L')
        await plot.get('[role="button"]').trigger('focus')
        await plot.get('[role="button"]').trigger('keydown', {key: 'ArrowRight'})
        expect(plot.get('output').text()).toContain('20 %')
        await plot.get('[role="button"]').trigger('keydown', {key: 'Enter'})
        expect(plot.get('table').text()).toContain('unknown')
    })
    it('draws only one point and moves it when inspecting', async () => {
        const plot = mount(ResourceSparkline, {props: {label: 'CPU', unit: '%', value: 30, limit: 100,
            samples: [{at: '2026-11-27T12:00:00Z', value: 10}, {at: '2026-11-27T12:00:20Z', value: 20}, {at: '2026-11-27T12:00:40Z', value: 30}],
        }})
        expect(plot.findAll('circle')).toHaveLength(1)
        expect(plot.get('circle').attributes('cx')).toBe('100')
        await plot.get('svg').trigger('focus')
        expect(plot.get('circle').attributes('cx')).toBe('0')
        await plot.get('svg').trigger('keydown', {key: 'ArrowRight'})
        expect(plot.get('circle').attributes('cx')).toBe('50')
        const svg = plot.get('svg')
        svg.element.getBoundingClientRect = () => ({left: 0, width: 100} as DOMRect)
        await svg.trigger('pointermove', {clientX: 100})
        expect(plot.get('output').text()).toContain('30 %')
        expect(plot.get('circle').attributes('cx')).toBe('100')
    })

    it('splits gaps over a minute and scales the line to the limit', async () => {
        const plot = mount(ResourceSparkline, {props: {label: 'CPU', unit: '%', value: 50, limit: 100,
            samples: [{at: '2026-11-27T12:00:00Z', value: 0}, {at: '2026-11-27T12:01:00Z', value: 50}, {at: '2026-11-27T12:02:01Z', value: 100}],
        }})
        expect(plot.findAll('path').map(path => path.attributes('d'))).toEqual([
            'M0,38 L49.586776859504134,20', 'M100,2',
        ])
        await plot.setProps({limit: 200})
        expect(plot.findAll('path')[1].attributes('d')).toBe('M100,20')
    })

    it('keeps unknown samples and timestamps accessible and exposes keyboard inspection', async () => {
        const plot = mount(ResourceSparkline, {props: {label: 'CPU', unit: '%', value: 380, limit: 400,
            samples: [{at: '2026-11-27T12:00:00Z', value: 80}, {at: '2026-11-27T12:00:20Z', value: null}, {at: '2026-11-27T12:00:40Z', value: 380}],
        }})
        expect(plot.get('figcaption').text()).toBe('CPU: 380 % · limit 400 %')
        expect(plot.find('table').exists()).toBe(false)
        ;(plot.get('details').element as HTMLDetailsElement).open = true
        await plot.get('details').trigger('toggle')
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
