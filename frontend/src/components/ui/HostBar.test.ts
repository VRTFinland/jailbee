import {flushPromises, mount} from '@vue/test-utils'
import {describe, expect, it} from 'vitest'
import samples from '../../test-data/protocol-samples.json'
import type {ContainerRow, HostStatus} from '../../protocol'
import {createMemoryHistory, createRouter} from 'vue-router'
import HostBar from './HostBar.vue'
import {ICON_PATHS, type IconName} from './material-symbols/paths'

const host = samples.front_pages.host_bar.host as HostStatus

describe('HostBar', () => {
    it('applies the interactive state layer only to ranked segments', () => {
        const wrapper = mount(HostBar, {props: {host}})
        for (const segment of wrapper.findAll('.host-segment')) {
            expect(segment.classes().includes('ui-state-layer')).toBe(['mem', 'load'].includes(segment.attributes('data-kind')!))
        }
        wrapper.unmount()
    })
    it('shows a tip on hover and opens the ranked panel only on activation', async () => {
        const wrapper = mount(HostBar, {props: {host}, attachTo: document.body})
        const load = wrapper.get('[data-kind="load"]')
        await load.trigger('mouseenter')
        expect(wrapper.get('[role="tooltip"]').text()).toContain('Load over CPU cores')
        expect(wrapper.find('[role="region"]').exists()).toBe(false)
        expect(load.attributes('aria-expanded')).toBe('false')
        expect(load.attributes('aria-controls')).toBeUndefined()
        await load.trigger('focus')
        expect(load.attributes('aria-expanded')).toBe('false')
        await load.trigger('click')
        expect(load.attributes('aria-expanded')).toBe('true')
        expect(wrapper.find('[role="region"]').exists()).toBe(true)
        await load.trigger('mouseleave')
        expect(wrapper.find('[role="region"]').exists()).toBe(true)
        await load.trigger('click')
        expect(wrapper.find('[role="region"]').exists()).toBe(false)
        wrapper.unmount()
    })
    it('does not expose buttons as list items', () => {
        const wrapper = mount(HostBar, {props: {host}})
        const list = wrapper.get('ul')
        expect(list.findAll('li').every(item => !item.attributes('role'))).toBe(true)
        expect(list.get('li [role="button"]').attributes('aria-expanded')).toBe('false')
    })
    it('exposes the ranked popover and its expanded state on focus and Escape', async () => {
        const wrapper = mount(HostBar, {props: {host}, attachTo: document.body})
        const load = wrapper.get('[data-kind="load"]')
        expect(load.attributes('aria-expanded')).toBe('false')
        await load.trigger('focus')
        await load.trigger('click')
        const popover = wrapper.get('[role="region"]')
        expect(load.attributes('aria-expanded')).toBe('true')
        expect(load.attributes('aria-controls')).toBe(popover.attributes('id'))
        await load.trigger('keydown', {key: 'Escape'})
        expect(load.attributes('aria-expanded')).toBe('false')
        expect(wrapper.find('[role="region"]').exists()).toBe(false)
        await load.trigger('keydown', {key: 'Enter'})
        expect(load.attributes('aria-expanded')).toBe('true')
        await load.trigger('keydown', {key: ' '})
        expect(load.attributes('aria-expanded')).toBe('false')
        wrapper.unmount()
    })
    it('restores segment focus without reopening when Escape is pressed on a row link', async () => {
        const row = {name: 'work', short_name: 'work', state: 'Running', agent: null, phase: null, cells: ['work'], depth: 0, orchestrator: false, child_count: 0, child: null, card: {sessions: [], cpu: {percent: 42, limit_cores: 2, load_level: 'ok'}, memory: {used_bytes: null, limit_bytes: null, load_level: 'ok'}, git: {ahead: null, behind: null}}} as ContainerRow
        const router = createRouter({history: createMemoryHistory(), routes: [{path: '/containers/:name', name: 'container', component: {template: '<div />'}}]})
        const wrapper = mount(HostBar, {props: {host, containers: [row]}, global: {plugins: [router]}, attachTo: document.body})
        const segment = wrapper.get('[data-kind="load"]')
        ;(segment.element as HTMLElement).focus()
        await segment.trigger('click')
        const link = wrapper.get('[data-row-density] a')
        ;(link.element as HTMLElement).focus()
        await link.trigger('keydown', {key: 'Escape'})
        await wrapper.vm.$nextTick()
        expect(document.activeElement).toBe(segment.element)
        expect(wrapper.find('.host-popover').exists()).toBe(false)
        wrapper.unmount()
    })
    it('ranks live running containers by CPU and navigates to a row', async () => {
        const row = (name: string, percent: number, state = 'Running'): ContainerRow => ({name, short_name: name, state, agent: null, phase: null, cells: [name], depth: 0, orchestrator: false, child_count: 0, child: null, card: {sessions: [], cpu: {percent, limit_cores: 2, load_level: 'ok'}, memory: {used_bytes: null, limit_bytes: null, load_level: 'ok'}, git: {ahead: null, behind: null}}})
        const router = createRouter({history: createMemoryHistory(), routes: [{path: '/', component: {template: '<div />'}}, {path: '/containers/:name', name: 'container', component: {template: '<div />'}}]})
        await router.push('/')
        const rows = [row('z', 40), row('b', 60), row('a', 60), row('d', 30), row('e', 20), row('f', 10), row('stopped', 99, 'Stopped')]
        const wrapper = mount(HostBar, {props: {host, containers: rows}, global: {plugins: [router]}, attachTo: document.body})
        await wrapper.get('[data-kind="load"]').trigger('click')
        expect(wrapper.text()).toContain('Load over CPU cores 5.00 / 8 · ok')
        expect(wrapper.findAll('[data-row-density]').map(item => item.attributes('data-container'))).toEqual(['a', 'b', 'z', 'd', 'e'])
        expect(wrapper.get('[data-row-density]').text()).toContain('60%')
        const load = wrapper.get('[data-kind="load"]')
        ;(load.element as HTMLElement).focus()
        const link = wrapper.get('[data-row-density] a')
        ;(link.element as HTMLElement).focus()
        await wrapper.vm.$nextTick()
        expect(wrapper.find('[data-row-density]').exists()).toBe(true)
        await link.trigger('click')
        await flushPromises()
        expect(router.currentRoute.value.params.name).toBe('a')
        await wrapper.setProps({containers: [row('new', 90)]})
        await wrapper.get('[data-kind="load"]').trigger('click')
        expect(wrapper.findAll('[data-row-density]').map(item => item.attributes('data-container'))).toEqual(['new'])
        await wrapper.setProps({containers: [row('stopped', 90, 'Stopped')]})
        expect(wrapper.findAll('[data-row-density]')).toHaveLength(0)
        wrapper.unmount()
    })
    it('omits unknown CPU and memory values while retaining zero values', async () => {
        const row = (name: string, cpu: number | null, memory: number | null): ContainerRow => ({name, short_name: name, state: 'Running', agent: null, phase: null, cells: [name], depth: 0, orchestrator: false, child_count: 0, child: null, card: {sessions: [], cpu: {percent: cpu, limit_cores: 2, load_level: 'ok'}, memory: {used_bytes: memory, limit_bytes: null, load_level: 'ok'}, git: {ahead: null, behind: null}}})
        const router = createRouter({history: createMemoryHistory(), routes: [{path: '/containers/:name', name: 'container', component: {template: '<div />'}}]})
        const wrapper = mount(HostBar, {props: {host, containers: [row('unknown', null, null), row('zero', 0, 0)]}, global: {plugins: [router]}})
        const names = () => wrapper.findAll('[data-row-density]').map(item => item.attributes('data-container'))
        for (const kind of ['load', 'mem']) {
            await wrapper.get(`[data-kind="${kind}"]`).trigger('click')
            expect(names()).toEqual(['zero'])
        }
        wrapper.unmount()
    })
    it('uses a shared magnitude scale for ranked CPU and unlimited memory', async () => {
        const row = (name: string, cpu: number, used: number): ContainerRow => ({name, short_name: name, state: 'Running', agent: null, phase: null, cells: [name], depth: 0, orchestrator: false, child_count: 0, child: null, card: {sessions: [], cpu: {percent: cpu, limit_cores: 4, load_level: 'mid'}, memory: {used_bytes: used, limit_bytes: null, load_level: 'hi'}, git: {ahead: null, behind: null}}})
        const router = createRouter({history: createMemoryHistory(), routes: [{path: '/containers/:name', name: 'container', component: {template: '<div />'}}]})
        const wrapper = mount(HostBar, {props: {host, containers: [row('large', 200, 1000), row('small', 50, 250)]}, global: {plugins: [router]}})
        await wrapper.get('[data-kind="mem"]').trigger('click')
        expect(wrapper.get('[data-container="large"] .ui-load-fill').attributes('style')).toContain('100%')
        expect(wrapper.get('[data-container="small"] .ui-load-fill').attributes('style')).toContain('25%')
        expect(wrapper.get('[data-container="large"] .density-bar').attributes('data-level')).toBe('crit')
        await wrapper.get('[data-kind="load"]').trigger('click')
        expect(wrapper.get('[data-container="small"] .ui-load-fill').attributes('style')).toContain('25%')
        wrapper.unmount()
    })
    it('ranks running containers by memory used bytes', async () => {
        const row = (name: string, used: number, limit: number, state = 'Running'): ContainerRow => ({name, short_name: name, state, agent: null, phase: null, cells: [name], depth: 0, orchestrator: false, child_count: 0, child: null, card: {sessions: [], cpu: {percent: 1000 - used, limit_cores: 2, load_level: 'ok'}, memory: {used_bytes: used, limit_bytes: limit, load_level: 'ok'}, git: {ahead: null, behind: null}}})
        const router = createRouter({history: createMemoryHistory(), routes: [{path: '/', component: {template: '<div />'}}, {path: '/containers/:name', name: 'container', component: {template: '<div />'}}]})
        await router.push('/')
        const rows = [row('z', 60, 1000), row('b', 500, 1000), row('a', 500, 1000), row('d', 400, 1000), row('e', 300, 1000), row('f', 200, 1000), row('stopped', 900, 1000, 'Stopped'), row('unknown', 0, 0)]
        const wrapper = mount(HostBar, {props: {host, containers: rows}, global: {plugins: [router]}, attachTo: document.body})
        const names = () => wrapper.findAll('[data-row-density]').map(item => item.attributes('data-container'))

        await wrapper.get('[data-kind="mem"]').trigger('click')
        expect(wrapper.get('.host-summary').text()).toContain('Memory 88 %')
        expect(wrapper.findAll('[data-row-density]')).toHaveLength(5)
        expect(names()).toEqual(['a', 'b', 'd', 'e', 'f'])
        expect(wrapper.findAll('[data-row-density]')[0]!.text()).toContain('500 B')
        const popover = wrapper.get('.host-popover')
        await wrapper.get('[data-kind="mem"]').trigger('mouseleave', {relatedTarget: popover.element})
        expect(wrapper.find('.host-popover').exists()).toBe(true)
        await wrapper.get('[data-kind="mem"]').trigger('click')
        const swap = wrapper.get('[data-kind="swap"]')
        expect(swap.attributes('role')).toBeUndefined()
        await swap.trigger('mouseenter')
        expect(wrapper.get('[role="tooltip"]').text()).toContain('0 B / 4.0 GiB')
        expect(wrapper.find('.host-popover').exists()).toBe(false)

        await wrapper.get('[data-kind="pool"]').trigger('mouseenter')
        expect(wrapper.get('[role="tooltip"]').text()).toContain('Pool 97 %')
        await wrapper.get('[data-kind="root"]').trigger('mouseenter')
        expect(wrapper.get('[role="tooltip"]').text()).toContain('Disk / 25 %')
        wrapper.unmount()
    })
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
            'Memory 88 % · 14.0 / 16.0 GiB · low free memory',
            'Swap 0 % · 0 B / 4.0 GiB · ok',
            'Load over CPU cores 5.00 / 8 · ok',
            'Pool 97 % · 97.0 / 100.0 GiB · very low free space',
            'Disk / 25 % · 50.0 / 200.0 GiB · ok',
        ])
        expect(wrapper.find('[role="tooltip"]').exists()).toBe(false)
        wrapper.unmount()
    })
    it('opens the tooltip on keyboard focus and closes it on blur or Escape', async () => {
        const wrapper = mount(HostBar, {props: {host}, attachTo: document.body})
        const mem = wrapper.get('[data-kind="mem"]')
        await mem.trigger('focus')
        // The segment's name carries the whole detail; the visual chip is not announced twice.
        expect(mem.attributes('aria-label')).toBe('Memory 88 % · 14.0 / 16.0 GiB · low free memory')
        expect(wrapper.get('[role="tooltip"]').text()).toBe('Memory 88 % · 14.0 / 16.0 GiB · low free memory')
        let reachedDocument = false
        const listener = () => { reachedDocument = true }
        document.addEventListener('keydown', listener)
        mem.element.dispatchEvent(new KeyboardEvent('keydown', {key: 'Escape', bubbles: true}))
        await wrapper.vm.$nextTick()
        expect(wrapper.find('.host-popover').exists()).toBe(false)
        // A handled Escape stops there (an enclosing sheet or dialog keeps its own Escape).
        expect(reachedDocument).toBe(false)
        // With nothing open, Escape passes through.
        mem.element.dispatchEvent(new KeyboardEvent('keydown', {key: 'Escape', bubbles: true}))
        expect(reachedDocument).toBe(true)
        document.removeEventListener('keydown', listener)
        await mem.trigger('blur')
        await wrapper.get('[data-kind="pool"]').trigger('focus')
        expect(wrapper.get('[role="tooltip"]').text()).toContain('Pool 97 %')
        await wrapper.get('[data-kind="pool"]').trigger('blur')
        expect(wrapper.find('[role="tooltip"]').exists()).toBe(false)
        wrapper.unmount()
    })
    it('is one tab stop; arrow keys, Home and End move between segments', async () => {
        const wrapper = mount(HostBar, {props: {host}, attachTo: document.body})
        const tabindex = () => wrapper.findAll('.host-segment').map(s => s.attributes('tabindex'))
        expect(tabindex()).toEqual(['0', '-1', '-1', '-1', '-1'])
        const mem = wrapper.get('[data-kind="mem"]')
        ;(mem.element as HTMLElement).focus()
        await mem.trigger('keydown', {key: 'ArrowRight'})
        expect(document.activeElement).toBe(wrapper.get('[data-kind="swap"]').element)
        expect(tabindex()).toEqual(['-1', '0', '-1', '-1', '-1'])
        expect(wrapper.get('[role="tooltip"]').text()).toContain('Swap 0 %')
        await wrapper.get('[data-kind="swap"]').trigger('keydown', {key: 'End'})
        expect(document.activeElement).toBe(wrapper.get('[data-kind="root"]').element)
        await wrapper.get('[data-kind="root"]').trigger('keydown', {key: 'ArrowRight'})
        expect(document.activeElement).toBe(wrapper.get('[data-kind="root"]').element)
        await wrapper.get('[data-kind="root"]').trigger('keydown', {key: 'Home'})
        expect(document.activeElement).toBe(mem.element)
        await mem.trigger('keydown', {key: 'ArrowLeft'})
        expect(document.activeElement).toBe(mem.element)
        wrapper.unmount()
    })
    it('keeps the open tooltip on its metric when the swap segment appears or goes', async () => {
        const noSwap = {segments: host.segments.filter(s => s.kind !== 'swap')}
        const wrapper = mount(HostBar, {props: {host: noSwap}, attachTo: document.body})
        await wrapper.get('[data-kind="pool"]').trigger('mouseenter')
        expect(wrapper.get('[role="tooltip"]').text()).toContain('Pool 97 %')
        await wrapper.setProps({host})
        expect(wrapper.get('[role="tooltip"]').text()).toContain('Pool 97 %')
        await wrapper.setProps({host: noSwap})
        expect(wrapper.get('[role="tooltip"]').text()).toContain('Pool 97 %')
        await wrapper.get('[data-kind="mem"]').trigger('mouseenter')
        await wrapper.setProps({host: {segments: host.segments.filter(s => s.kind !== 'mem')}})
        // The metric it named is gone: the tooltip closes rather than naming a neighbour.
        expect(wrapper.find('[role="tooltip"]').exists()).toBe(false)
        wrapper.unmount()
    })
    it('toggles the tooltip with a tap, as on touch', async () => {
        const wrapper = mount(HostBar, {props: {host}, attachTo: document.body})
        const swap = wrapper.get('[data-kind="swap"]')
        const tap = async () => {
            await swap.trigger('pointerdown', {pointerType: 'touch'})
            // A touch also fires an emulated mouseenter and moves focus before its click.
            await swap.trigger('mouseenter')
            await swap.trigger('focus')
            await swap.trigger('click')
        }
        await tap()
        expect(wrapper.get('[role="tooltip"]').text()).toContain('Swap 0 %')
        await tap()
        expect(wrapper.find('[role="tooltip"]').exists()).toBe(false)
        wrapper.unmount()
    })
    it('keeps a hover-opened tooltip open when the mouse clicks the segment', async () => {
        const wrapper = mount(HostBar, {props: {host}, attachTo: document.body})
        const mem = wrapper.get('[data-kind="mem"]')
        await mem.trigger('mouseenter')
        await mem.trigger('pointerdown', {pointerType: 'mouse'})
        await mem.trigger('focus')
        await mem.trigger('click')
        expect(wrapper.find('.host-popover').exists()).toBe(true)
        wrapper.unmount()
    })
    it('closes a tapped tooltip when a tap lands outside the row', async () => {
        const wrapper = mount(HostBar, {props: {host}, attachTo: document.body})
        const mem = wrapper.get('[data-kind="mem"]')
        await mem.trigger('pointerdown', {pointerType: 'touch'})
        await mem.trigger('click')
        expect(wrapper.find('.host-popover').exists()).toBe(true)
        document.body.dispatchEvent(new Event('pointerdown', {bubbles: true}))
        await wrapper.vm.$nextTick()
        expect(wrapper.find('.host-popover').exists()).toBe(false)
        wrapper.unmount()
    })
    it('words each kind\'s warn and crit level', async () => {
        const segments: HostStatus['segments'] = [
            {kind: 'swap', label: 'Swap', text: '3.0G/4.0G', short: '75%', fraction: 0.75, level: 'warn'},
            {kind: 'load', label: 'Load', text: '12.00 / 8', short: '12.00', fraction: null, level: 'crit'},
            {kind: 'load', label: 'Load2', text: '7.00 / 8', short: '7.00', fraction: null, level: 'warn'},
            {kind: 'root', label: '/', text: '512.0M/1.0T', short: '50%', fraction: 0.5, level: 'crit'},
        ]
        const wrapper = mount(HostBar, {props: {host: {segments}}})
        expect(wrapper.findAll('.host-segment').map(s => s.attributes('aria-label'))).toEqual([
            'Swap 75 % · 3.0 / 4.0 GiB · low free swap',
            'Load over CPU cores 12.00 / 8 · very high load',
            'Load over CPU cores 7.00 / 8 · high load',
            'Disk / 50 % · 512.0 MiB / 1.0 TiB · very low free space',
        ])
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
