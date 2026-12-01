import {mount} from '@vue/test-utils'
import {describe, expect, it} from 'vitest'
import samples from '../../test-data/protocol-samples.json'
import type {HostStatus} from '../../protocol'
import HostBar from './HostBar.vue'
import {ICON_PATHS, type IconName} from './material-symbols/paths'

const host = samples.front_pages.host_bar.host as HostStatus

describe('HostBar', () => {
    it('renders a segment per figure with the server-classified level', () => {
        const wrapper = mount(HostBar, {props: {host}})
        const segments = wrapper.findAll('.host-segment')
        expect(segments.map(s => s.attributes('data-kind'))).toEqual(['mem', 'swap', 'load', 'pool', 'root'])
        expect(segments.map(s => s.attributes('data-level'))).toEqual(['warn', 'ok', 'ok', 'crit', 'ok'])
        expect(segments[0].get('.host-full').text()).toBe('14.0G/16.0G')
        expect(segments[2].get('.host-full').text()).toBe('5.00 / 8')
        expect(segments[3].get('.host-fill').attributes('style')).toContain('width: 97%')
    })
    it('carries the phone form: percentages, and the bare load, in their own element', () => {
        const wrapper = mount(HostBar, {props: {host}})
        expect(wrapper.findAll('.host-short').map(s => s.text())).toEqual(['88%', '0%', '5.00', '97%', '25%'])
    })
    it('shows an icon per kind and no text label', () => {
        const wrapper = mount(HostBar, {props: {host}})
        expect(wrapper.find('.host-label').exists()).toBe(false)
        const paths = wrapper.findAll('.host-segment').map(s => s.get('svg path').attributes('d'))
        expect(paths).toEqual(['memory', 'swap-horiz', 'speed', 'layers', 'hard-drive'].map(name => ICON_PATHS[name as IconName]))
    })
    it('names the metric, the full figure and the level in the tooltip', () => {
        const wrapper = mount(HostBar, {props: {host}})
        expect(wrapper.findAll('.host-segment').map(s => s.attributes('title'))).toEqual([
            'Memory: 14.0G/16.0G (warn)',
            'Swap: 0B/4.0G (ok)',
            'Load over CPU cores: 5.00 / 8 (ok)',
            expect.stringMatching(/^Pool: .+ \(crit\)$/),
            expect.stringMatching(/^Disk \/: .+ \(ok\)$/),
        ])
    })
    it('draws no bar for the load, which has no used share', () => {
        const wrapper = mount(HostBar, {props: {host}})
        expect(wrapper.get('[data-kind="load"]').find('.host-track').exists()).toBe(false)
    })
    it('omits the swap segment when the server sends none', () => {
        const segments = host.segments.filter(s => s.kind !== 'swap')
        const wrapper = mount(HostBar, {props: {host: {segments}}})
        expect(wrapper.find('[data-kind="swap"]').exists()).toBe(false)
    })
})
