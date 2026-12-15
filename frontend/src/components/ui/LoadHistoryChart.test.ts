import {mount} from '@vue/test-utils'
import {afterEach, beforeEach, describe, expect, it} from 'vitest'
import LoadHistoryChart from './LoadHistoryChart.vue'

// Local clock times are asserted in a fixed zone: 10:00 UTC is 12:00 in Helsinki in December.
let originalTz: string | undefined
beforeEach(() => { originalTz = process.env.TZ; process.env.TZ = 'Europe/Helsinki' })
afterEach(() => { if (originalTz === undefined) delete process.env.TZ; else process.env.TZ = originalTz })

const T0 = Date.UTC(2026, 11, 15, 10, 0)
const at = (seconds: number) => new Date(T0 + seconds * 1000).toISOString()
/** Samples every 30 s from `start` seconds, one per value. */
const series = (values: number[], start = 0) => values.map((value, i) => ({at: at(start + i * 30), value}))
const yOf = (d: string) => [...d.matchAll(/[ML]-?[\d.]+,(-?[\d.]+)/g)].map(m => Number(m[1]))

describe('LoadHistoryChart', () => {
    it('draws a dashed CPUs reference line at the CPU count, inside a range that includes it', () => {
        // Load stayed at 2 on an 8-CPU host: the axis still reaches 8, so 2 sits a quarter of the way up.
        const chart = mount(LoadHistoryChart, {props: {samples: series([2, 2, 2]), cpus: series([8])}})
        const reference = chart.get('.load-history-cpus')
        const [refY] = yOf(reference.attributes('d')!)
        const [lineY] = yOf(chart.get('.load-history-line').attributes('d')!)
        const bottom = 38, top = 2
        expect(refY).toBeCloseTo(top, 5)
        expect(lineY).toBeCloseTo(bottom - (bottom - top) / 4, 5)
        expect(chart.get('.load-history-cpus-label').text()).toBe('CPUs')
    })
    it('lets a load above the CPU count set the top and keeps the reference line below it', () => {
        const chart = mount(LoadHistoryChart, {props: {samples: series([4, 16]), cpus: series([8])}})
        const [refY] = yOf(chart.get('.load-history-cpus').attributes('d')!)
        expect(refY).toBeCloseTo(20, 5) // 8 of 16: half way between 38 and 2
    })
    it('breaks the line where samples are more than three intervals apart', () => {
        // 0, 30, 60 s; then 150 s (90 s later: exactly three intervals, still joined); then 400 s (a gap).
        const samples = [...series([1, 2, 3]), {at: at(150), value: 2}, {at: at(400), value: 1}, {at: at(430), value: 1}]
        const chart = mount(LoadHistoryChart, {props: {samples, cpus: series([8])}})
        const lines = chart.findAll('.load-history-line').map(p => p.attributes('d')!.match(/[ML]/g)!.join(''))
        expect(lines).toEqual(['MLLL', 'ML'])
    })
    it('labels the 12-hour axis with local hours', () => {
        // The last sample is at 11:30 UTC, 13:30 in Helsinki: the window runs 01:30 to 13:30.
        const chart = mount(LoadHistoryChart, {props: {samples: series([1, 2], 1.5 * 3600 - 30), cpus: series([8])}})
        const ticks = chart.findAll('.load-history-axis span')
        expect(ticks.map(t => t.text())).toEqual(['03:00', '06:00', '09:00', '12:00'])
        expect(ticks.map(t => t.attributes('style'))).toEqual(['left: 12.5%;', 'left: 37.5%;', 'left: 62.5%;', 'left: 87.5%;'])
    })
    it('names the chart by its content and range', () => {
        const chart = mount(LoadHistoryChart, {props: {samples: series([1, 2.5, 2]), cpus: series([8])}})
        // The last sample is 10:01 UTC, 12:01 local.
        expect(chart.get('svg').attributes('aria-label')).toBe('Host load average, 00:01 to 12:01, peak 2.50, 8 CPUs. Use arrow keys to read values.')
    })
    it('moves a live readout along the samples with the arrow keys', async () => {
        const chart = mount(LoadHistoryChart, {props: {samples: series([1, 2.314, 3]), cpus: series([8])}})
        const readout = chart.get('output')
        expect(readout.attributes('aria-live')).toBe('polite')
        expect(readout.text()).toBe('')
        const svg = chart.get('svg')
        expect(svg.attributes('tabindex')).toBe('0')
        await svg.trigger('focus')
        expect(readout.text()).toBe('3.00 at 12:01')
        await svg.trigger('keydown', {key: 'ArrowLeft'})
        expect(readout.text()).toBe('2.31 at 12:00')
        await svg.trigger('keydown', {key: 'ArrowLeft'})
        await svg.trigger('keydown', {key: 'ArrowLeft'})
        expect(readout.text()).toBe('1.00 at 12:00')
        await svg.trigger('keydown', {key: 'ArrowRight'})
        expect(readout.text()).toBe('2.31 at 12:00')
        await svg.trigger('keydown', {key: 'End'})
        expect(readout.text()).toBe('3.00 at 12:01')
        await svg.trigger('keydown', {key: 'Home'})
        expect(readout.text()).toBe('1.00 at 12:00')
    })
    it('reads the sample nearest the pointer and clears when it leaves', async () => {
        // Samples at the window's start, middle and end: 12:00, 18:00 and 00:00 local.
        const samples = [{at: at(0), value: 1}, {at: at(6 * 3600), value: 4.5}, {at: at(12 * 3600), value: 2}]
        const chart = mount(LoadHistoryChart, {props: {samples, cpus: series([8])}})
        const svg = chart.get('svg')
        svg.element.getBoundingClientRect = () => ({left: 100, width: 400, top: 0, height: 40, right: 500, bottom: 40, x: 100, y: 0, toJSON() {}})
        await svg.trigger('pointermove', {clientX: 310})
        expect(chart.get('output').text()).toBe('4.50 at 18:00')
        await svg.trigger('pointermove', {clientX: 120})
        expect(chart.get('output').text()).toBe('1.00 at 12:00')
        await svg.trigger('pointerleave')
        expect(chart.get('output').text()).toBe('')
    })
})
