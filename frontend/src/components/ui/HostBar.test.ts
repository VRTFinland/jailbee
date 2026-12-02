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
    it('words the metric, share, full figure and level in a tooltip chip, not a native title', async () => {
        const wrapper = mount(HostBar, {props: {host}, attachTo: document.body})
        const segments = wrapper.findAll('.host-segment')
        expect(segments.every(s => s.attributes('title') === undefined)).toBe(true)
        expect(wrapper.find('[role="tooltip"]').exists()).toBe(false)
        const texts: string[] = []
        for (const seg of segments) {
            await seg.trigger('mouseenter')
            texts.push(wrapper.get('[role="tooltip"]').text())
            await seg.trigger('mouseleave')
        }
        expect(texts).toEqual([
            'Memory 88 % · 14.0G/16.0G · low free memory',
            'Swap 0 % · 0B/4.0G · ok',
            'Load over CPU cores 5.00 / 8 · ok',
            'Pool 97 % · 97.0G/100.0G · very low free space',
            'Disk / 25 % · 50.0G/200.0G · ok',
        ])
        expect(wrapper.find('[role="tooltip"]').exists()).toBe(false)
        wrapper.unmount()
    })
    it('opens the tooltip on keyboard focus and closes it on blur or Escape', async () => {
        const wrapper = mount(HostBar, {props: {host}, attachTo: document.body})
        const mem = wrapper.get('[data-kind="mem"]')
        expect(mem.attributes('tabindex')).toBe('0')
        await mem.trigger('focus')
        const tip = wrapper.get('[role="tooltip"]')
        expect(mem.attributes('aria-describedby')).toBe(tip.attributes('id'))
        await mem.trigger('keydown', {key: 'Escape'})
        expect(wrapper.find('[role="tooltip"]').exists()).toBe(false)
        await mem.trigger('blur')
        await wrapper.get('[data-kind="pool"]').trigger('focus')
        expect(wrapper.get('[role="tooltip"]').text()).toContain('Pool 97 %')
        await wrapper.get('[data-kind="pool"]').trigger('blur')
        expect(wrapper.find('[role="tooltip"]').exists()).toBe(false)
        wrapper.unmount()
    })
    it('toggles the tooltip with a tap, as on touch', async () => {
        const wrapper = mount(HostBar, {props: {host}})
        const swap = wrapper.get('[data-kind="swap"]')
        await swap.trigger('click')
        expect(wrapper.get('[role="tooltip"]').text()).toContain('Swap 0 %')
        await swap.trigger('click')
        expect(wrapper.find('[role="tooltip"]').exists()).toBe(false)
    })
    it('draws no bar for the load, which has no used share', () => {
        const wrapper = mount(HostBar, {props: {host}})
        expect(wrapper.get('[data-kind="load"]').find('.host-fill').exists()).toBe(false)
    })
    it('omits the swap segment when the server sends none', () => {
        const segments = host.segments.filter(s => s.kind !== 'swap')
        const wrapper = mount(HostBar, {props: {host: {segments}}})
        expect(wrapper.find('[data-kind="swap"]').exists()).toBe(false)
    })
})
