import {readFileSync} from 'node:fs'
import path from 'node:path'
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
/** The chart as HostBar mounts it: `now` defaults to the last sample's time. */
type Sample = {at: string; value: number}
const chartOf = (samples: Sample[], extra: Record<string, unknown> = {}) =>
    mount(LoadHistoryChart, {props: {samples, cpus: series([8]), level: 'ok' as const, now: Date.parse(samples.at(-1)!.at), ...extra}})
const yOf = (d: string) => [...d.matchAll(/[ML]-?[\d.]+,(-?[\d.]+)/g)].map(m => Number(m[1]))

describe('LoadHistoryChart', () => {
    it('draws a dashed CPUs reference line at the CPU count, inside a range that includes it', () => {
        // Load stayed at 2 on an 8-CPU host: the axis still reaches 8, so 2 sits a quarter of the way up.
        const chart = chartOf(series([2, 2, 2]))
        const reference = chart.get('.load-history-cpus')
        const [refY] = yOf(reference.attributes('d')!)
        const [lineY] = yOf(chart.get('.load-history-line').attributes('d')!)
        const bottom = 38, top = 2
        expect(refY).toBeCloseTo(top, 5)
        expect(lineY).toBeCloseTo(bottom - (bottom - top) / 4, 5)
        expect(chart.get('.load-history-cpus-label').text()).toBe('CPUs')
    })
    it('lets a load above the CPU count set the top and keeps the reference line below it', () => {
        const chart = chartOf(series([4, 16]))
        const [refY] = yOf(chart.get('.load-history-cpus').attributes('d')!)
        expect(refY).toBeCloseTo(20, 5) // 8 of 16: half way between 38 and 2
    })
    it('draws the CPUs line as steps from the change points alone, edge to edge', () => {
        // The reply carries the window's first count and each change: 8 from the start, 16 from 6 h.
        const samples = [{at: at(0), value: 1}, {at: at(12 * 3600), value: 2}]
        const chart = chartOf(samples, {cpus: [{at: at(0), value: 8}, {at: at(6 * 3600), value: 16}]})
        const d = chart.get('.load-history-cpus').attributes('d')!
        const top = 2, eight = 20 // 16 is the top; 8 is half way between 38 and 2
        expect(d).toBe(`M0,${eight} L50,${eight} L50,${top} L100,${top}`)
    })
    it('starts the CPUs line at the first count it knows, not at the left edge', () => {
        // History begins 3 h into the window: no count is known before it.
        const samples = [{at: at(3 * 3600), value: 1}, {at: at(12 * 3600), value: 2}]
        const chart = chartOf(samples, {now: T0 + 12 * 3600_000, cpus: [{at: at(3 * 3600), value: 8}]})
        expect(chart.get('.load-history-cpus').attributes('d')).toBe('M25,2 L100,2')
    })
    it('scales to the CPU counts in effect within the window only', () => {
        // 32 CPUs gave way to 8 before the window began, and 64 arrive after now: the top is 8.
        const cpus = [{at: at(-14 * 3600), value: 32}, {at: at(-13 * 3600), value: 8}, {at: at(3600), value: 64}]
        const chart = chartOf(series([2, 2, 2]), {cpus})
        const [refY] = yOf(chart.get('.load-history-cpus').attributes('d')!)
        const [lineY] = yOf(chart.get('.load-history-line').attributes('d')!)
        expect(refY).toBeCloseTo(2, 5)
        expect(lineY).toBeCloseTo(29, 5) // 2 of 8: a quarter of the way up from 38
        expect(chart.get('svg').attributes('aria-label')).toContain(', 8 CPUs.')
    })
    it('breaks the line where samples are more than three intervals apart', () => {
        // 0, 30, 60 s; then 150 s (90 s later: exactly three intervals, still joined); then 400 s (a gap).
        const samples = [...series([1, 2, 3]), {at: at(150), value: 2}, {at: at(400), value: 1}, {at: at(430), value: 1}]
        const chart = chartOf(samples)
        const lines = chart.findAll('.load-history-line').map(p => p.attributes('d')!.match(/[ML]/g)!.join(''))
        expect(lines).toEqual(['MLLL', 'ML'])
    })
    it('draws a lone sample as a separate round dot, alone or between two gaps', () => {
        // A zero-length segment with round caps renders as a dot; a bare moveto renders nothing.
        const dot = (d: string) => /^M(-?[\d.]+),(-?[\d.]+) L\1,\2$/.test(d)
        const single = chartOf(series([2]))
        expect(single.findAll('.load-history-line')).toHaveLength(0)
        const marker = single.get('.load-history-dot')
        expect(dot(marker.attributes('d')!)).toBe(true)
        expect(marker.attributes('stroke-linecap')).toBe('round')
        // 0 and 30 s joined; 400 s alone between two gaps; 800 and 830 s joined.
        const samples = [...series([1, 2]), {at: at(400), value: 3}, ...series([1, 2], 800)]
        const chart = chartOf(samples)
        expect(chart.findAll('.load-history-line').map(p => dot(p.attributes('d')!))).toEqual([false, false])
        const dots = chart.findAll('.load-history-dot')
        expect(dots).toHaveLength(1)
        expect(dot(dots[0]!.attributes('d')!)).toBe(true)
    })
    it('labels the 12-hour axis with local hours', () => {
        // The last sample is at 11:30 UTC, 13:30 in Helsinki: the window runs 01:30 to 13:30.
        const chart = chartOf(series([1, 2], 1.5 * 3600 - 30))
        const ticks = chart.findAll('.load-history-axis span')
        expect(ticks.map(t => t.text())).toEqual(['03:00', '06:00', '09:00', '12:00'])
        expect(ticks.map(t => t.attributes('style'))).toEqual(['left: 12.5%;', 'left: 37.5%;', 'left: 62.5%;', 'left: 87.5%;'])
    })
    it('names the chart by its content and range', () => {
        const chart = chartOf(series([1, 2.5, 2]))
        // The last sample is 10:01 UTC, 12:01 local.
        expect(chart.get('svg').attributes('aria-label')).toBe('Host load average, 00:01 to 12:01, peak 2.50, 8 CPUs. Use arrow keys to read values.')
    })
    it('ends the axis at now, so a trailing stretch without samples stays empty', () => {
        // Samples 10:00 to 10:01 UTC; now is 13:01 UTC (15:01 local), three hours later.
        const now = T0 + (3 * 3600 + 60) * 1000
        const chart = chartOf(series([1, 2.5, 2]), {now})
        const xs = [...chart.get('.load-history-line').attributes('d')!.matchAll(/[ML](-?[\d.]+),/g)].map(m => Number(m[1]))
        expect(xs.at(-1)).toBeCloseTo(75, 5) // three of twelve hours before the right edge
        expect(chart.get('svg').attributes('aria-label')).toBe('Host load average, 03:01 to 15:01, peak 2.50, 8 CPUs. Use arrow keys to read values.')
        expect(chart.findAll('.load-history-axis span').map(t => t.text())).toEqual(['06:00', '09:00', '12:00'])
    })
    it('draws nothing outside the window, so no sample overhangs either edge', () => {
        // now is 12:00 UTC; one sample 13 h before it, three inside, one 10 min after it.
        const now = T0 + 2 * 3600_000
        const samples = [{at: at(-11 * 3600), value: 9}, ...series([1, 2, 3], 3600), {at: at(2 * 3600 + 600), value: 7}]
        const chart = chartOf(samples, {now, cpus: [{at: at(-11 * 3600), value: 8}, {at: at(2 * 3600 + 600), value: 4}]})
        const xsOf = (d: string) => [...d.matchAll(/[ML](-?[\d.]+),/g)].map(m => Number(m[1]))
        const xs = chart.findAll('.load-history-line').flatMap(p => xsOf(p.attributes('d')!))
        expect(xs).toHaveLength(3)
        expect(xs.every(x => x >= 0 && x <= 100)).toBe(true)
        expect(xsOf(chart.get('.load-history-cpus').attributes('d')!).every(x => x >= 0 && x <= 100)).toBe(true)
        expect(chart.get('svg').attributes('aria-label')).toContain('peak 3.00')
    })
    it('marks the line with the load segment level', () => {
        expect(chartOf(series([1, 2]), {level: 'crit'}).get('.load-history').attributes('data-level')).toBe('crit')
        expect(chartOf(series([1, 2]), {level: 'warn'}).get('.load-history').attributes('data-level')).toBe('warn')
    })
    it('draws the e-ink loading frame as an in-flow dashed border, not an outline', () => {
        const chart = mount(LoadHistoryChart, {props: {samples: null, cpus: [], level: 'ok', now: T0}})
        const box = chart.get('.load-history')
        expect(box.attributes('aria-busy')).toBe('true')
        expect(box.find('.load-history-placeholder').exists()).toBe(true)
        expect(box.find('svg').exists()).toBe(false)
        // A dashed outline (or a positioned frame) on this box changes how Chromium rasterises
        // the text of the whole gallery page on a phone, so every phone gallery reference drifts.
        const source = readFileSync(path.join(import.meta.dirname, 'LoadHistoryChart.vue'), 'utf8')
        for (const scope of ['@scope ([data-theme="eink"])', '@scope ([data-profile="eink"])']) {
            const block = source.slice(source.indexOf(scope), source.indexOf('\n}', source.indexOf(scope)))
            expect(block).toMatch(/\.load-history-placeholder \{[^}]*border: var\(--md-load-history-frame\) dashed var\(--md-on-surface\)/)
            expect(block).not.toMatch(/\.load-history(\[aria-busy="true"\]|-placeholder) \{[^}]*(outline|position)/)
        }
    })
    it('shows an error in the same box instead of a chart', () => {
        const chart = mount(LoadHistoryChart, {props: {samples: [], cpus: [], level: 'ok', now: T0, error: 'Load history unavailable'}})
        const box = chart.get('.load-history')
        expect(box.text()).toBe('Load history unavailable')
        expect(box.attributes('aria-busy')).toBeUndefined()
        expect(box.find('svg').exists()).toBe(false)
        expect(box.text()).not.toMatch(/collecting/i)
    })
    it('moves a live readout along the samples with the arrow keys', async () => {
        const chart = chartOf(series([1, 2.314, 3]))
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
        const chart = chartOf(samples)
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
