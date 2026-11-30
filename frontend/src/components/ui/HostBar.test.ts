import {mount} from '@vue/test-utils'
import {describe, expect, it} from 'vitest'
import samples from '../../test-data/protocol-samples.json'
import type {HostStatus} from '../../protocol'
import HostBar from './HostBar.vue'

const host = samples.front_pages.host_bar.host as HostStatus

describe('HostBar', () => {
    it('renders a segment per figure with the server-classified level', () => {
        const wrapper = mount(HostBar, {props: {host}})
        const segments = wrapper.findAll('.host-segment')
        expect(segments.map(s => s.attributes('data-kind'))).toEqual(['mem', 'swap', 'load', 'pool', 'root'])
        expect(segments.map(s => s.attributes('data-level'))).toEqual(['warn', 'ok', 'ok', 'crit', 'ok'])
        expect(segments[0].get('.host-label').text()).toBe('Mem')
        expect(segments[0].get('.host-full').text()).toBe('14.0G/16.0G')
        expect(segments[2].get('.host-full').text()).toBe('5.00 / 8 CPU')
        expect(segments[3].get('.host-fill').attributes('style')).toContain('width: 97%')
    })
    it('carries the phone form: percentages, and the bare load, in their own element', () => {
        const wrapper = mount(HostBar, {props: {host}})
        expect(wrapper.findAll('.host-short').map(s => s.text())).toEqual(['88%', '0%', '5.00', '97%', '25%'])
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
