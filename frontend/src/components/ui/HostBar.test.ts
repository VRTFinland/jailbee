import {flushPromises, mount} from '@vue/test-utils'
import {describe, expect, it, vi} from 'vitest'
import samples from '../../test-data/protocol-samples.json'
import {PROTOCOL_VERSION, type ClientMessage, type ContainerRow, type HostStatus, type ServerMessage} from '../../protocol'
import {DASHBOARD, Dashboard} from '../../dashboard'
import type {SocketHandlers} from '../../socket'
import {createMemoryHistory, createRouter} from 'vue-router'
import HostBar from './HostBar.vue'
import {ICON_PATHS, type IconName} from './material-symbols/paths'

const host = samples.front_pages.host_bar.host as HostStatus

describe('HostBar', () => {
    it('closes replaced pool history and ignores its late reply', async () => {
        const pool = (name: string): HostStatus => ({...host, segments: [{...host.segments.find(s => s.kind === 'pool')!, label: 'Pool', pool: name}]})
        const receivers: ((reply: ServerMessage & {type: 'host_history'}) => void)[] = []
        const history = vi.fn((_metric: string, receive: (reply: ServerMessage & {type: 'host_history'}) => void, _pool?: string) => { receivers.push(receive); return () => {} })
        const wrapper = mount(HostBar, {props: {host: pool('alpha'), history}})
        await wrapper.get('[data-kind="pool"]').trigger('click')
        await wrapper.setProps({host: pool('beta')})
        expect(wrapper.find('[role="region"]').exists()).toBe(false)
        await wrapper.get('[data-kind="pool"]').trigger('click')
        expect(history.mock.calls[1]?.[0]).toBe('pool')
        expect(history.mock.lastCall?.[2]).toBe('beta')
        receivers[0]!({type: 'host_history', v: PROTOCOL_VERSION, request_id: 'old', metric: 'pool', samples: [], cpus: [], now: new Date().toISOString()})
        await wrapper.vm.$nextTick()
        expect(wrapper.get('.load-history').attributes('aria-busy')).toBe('true')
        wrapper.unmount()
    })
    it('applies the interactive state layer only to history segments', () => {
        const wrapper = mount(HostBar, {props: {host}})
        for (const segment of wrapper.findAll('.host-segment')) {
            expect(segment.classes().includes('ui-state-layer')).toBe(['mem', 'load', 'swap', 'pool', 'root'].includes(segment.attributes('data-kind')!))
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
        expect(swap.attributes('role')).toBe('button')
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
    it('toggles the pool history with a tap, as on touch', async () => {
        const wrapper = mount(HostBar, {props: {host}, attachTo: document.body})
        const swap = wrapper.get('[data-kind="pool"]')
        const tap = async () => {
            await swap.trigger('pointerdown', {pointerType: 'touch'})
            // A touch also fires an emulated mouseenter and moves focus before its click.
            await swap.trigger('mouseenter')
            await swap.trigger('focus')
            await swap.trigger('click')
        }
        await tap()
        expect(wrapper.get('[role="region"]').attributes('aria-label')).toContain('Pool 97 %')
        await tap()
        expect(wrapper.find('[role="region"]').exists()).toBe(false)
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

describe('HostBar history', () => {
    function connected() {
        const sent: ClientMessage[] = []
        let handlers!: SocketHandlers
        const dashboard = new Dashboard(h => { handlers = h; return {start() {}, stop() {}, send(message: ClientMessage) { sent.push(message); return true }} })
        dashboard.start()
        handlers.onConnectionChange?.(true)
        handlers.onMessage({type: 'hello', v: PROTOCOL_VERSION, device_name: 'test', view_timeout_seconds: 70})
        const requests = () => sent.filter((m): m is Extract<ClientMessage, {type: 'host_history'}> => m.type === 'host_history')
        const deliver = (message: ServerMessage) => handlers.onMessage(message)
        const setConnected = (value: boolean) => handlers.onConnectionChange?.(value)
        return {dashboard, requests, deliver, setConnected}
    }
    const at = (minutes: number) => new Date(Date.UTC(2026, 11, 15, 10, minutes)).toISOString()

    it('fetches the history on open, keeps a same-size placeholder, then draws the line', async () => {
        const {dashboard, requests, deliver} = connected()
        const wrapper = mount(HostBar, {props: {host}, attachTo: document.body, global: {provide: {[DASHBOARD]: dashboard}}})
        expect(requests()).toHaveLength(0)
        await wrapper.get('[data-kind="load"]').trigger('click')
        expect(requests()).toEqual([expect.objectContaining({metric: 'load1'})])
        const box = wrapper.get('.host-popover .load-history')
        expect(box.attributes('aria-busy')).toBe('true')
        expect(box.find('path').exists()).toBe(false)

        const samples = [0, 1, 2].map(i => ({at: at(i), value: [1, 4, 2][i]!}))
        deliver({type: 'host_history', v: PROTOCOL_VERSION, request_id: requests()[0]!.request_id, metric: 'load1', samples, cpus: [{at: at(0), value: 8}], now: at(2)})
        await flushPromises()
        const drawn = wrapper.get('.host-popover .load-history')
        expect(drawn.element).toBe(box.element) // the same box: the popover keeps its size
        expect(drawn.attributes('aria-busy')).toBeUndefined()
        const d = drawn.get('svg path').attributes('d')!
        expect(d.match(/[ML]/g)).toEqual(['M', 'L', 'L'])
        // The highest sample sits highest: y grows downwards.
        const ys = [...d.matchAll(/[ML][\d.]+,([\d.]+)/g)].map(m => Number(m[1]))
        expect(ys[1]).toBeLessThan(ys[2]!)
        expect(ys[2]).toBeLessThan(ys[0]!)
        // The top five list stays below the chart.
        const popover = wrapper.get('.host-popover').element
        expect(popover.querySelector('.load-history')!.compareDocumentPosition(popover.querySelector('.host-summary')!) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy()
        wrapper.unmount()
    })
    it('says history is being collected for an empty reply and fetches again on reopen', async () => {
        const {dashboard, requests, deliver} = connected()
        const wrapper = mount(HostBar, {props: {host}, attachTo: document.body, global: {provide: {[DASHBOARD]: dashboard}}})
        const load = wrapper.get('[data-kind="load"]')
        await load.trigger('click')
        deliver({type: 'host_history', v: PROTOCOL_VERSION, request_id: requests()[0]!.request_id, metric: 'load1', samples: [], cpus: [], now: at(0)})
        await flushPromises()
        expect(wrapper.get('.load-history').text()).toMatch(/collecting history/i)
        expect(wrapper.find('.load-history path').exists()).toBe(false)
        await load.trigger('click')
        expect(wrapper.find('.load-history').exists()).toBe(false)
        await load.trigger('click')
        expect(requests()).toHaveLength(2)
        expect(wrapper.get('.load-history').attributes('aria-busy')).toBe('true')
        wrapper.unmount()
    })
    it('draws the history from a given source without a dashboard', async () => {
        const metrics: string[] = []
        const history = (metric: string, receive: (reply: ServerMessage & {type: 'host_history'}) => void) => {
            metrics.push(metric)
            receive({type: 'host_history', v: PROTOCOL_VERSION, request_id: 'seed', metric, samples: [{at: at(0), value: 3}, {at: at(1), value: 5}], cpus: [{at: at(0), value: 8}], now: at(1)})
            return () => {}
        }
        const wrapper = mount(HostBar, {props: {host, history}, attachTo: document.body})
        await wrapper.get('[data-kind="load"]').trigger('click')
        expect(metrics).toEqual(['load1'])
        expect(wrapper.get('.load-history .load-history-line').attributes('d')).toMatch(/^M[\d.]+,[\d.]+ L/)
        wrapper.unmount()
    })
    it.each(['pool', 'root'] as const)('opens %s history with capacity and no ranked rows', async kind => {
        const calls: [string, string | undefined][] = []
        const history = (metric: string, receive: (reply: ServerMessage & {type: 'host_history'}) => void, pool?: string) => {
            calls.push([metric, pool])
            receive({type: 'host_history', v: PROTOCOL_VERSION, request_id: 'seed', metric, samples: [{at: at(0), value: 3}], cpus: [], capacity_bytes: [{at: at(0), value: 8}], now: at(1)})
            return () => {}
        }
        const diskHost: HostStatus = {segments: host.segments.map(s => s.kind === 'pool' ? {...s, pool: 'alpha'} : s)}
        const wrapper = mount(HostBar, {props: {host: diskHost, history}, attachTo: document.body})
        const segment = wrapper.get(`[data-kind="${kind}"]`)
        await segment.trigger('keydown', {key: 'Enter'})
        expect(calls).toEqual([[kind, kind === 'pool' ? 'alpha' : undefined]])
        expect(segment.attributes('aria-expanded')).toBe('true')
        expect(wrapper.get('.load-history-cpus-label').text()).toBe(kind === 'pool' ? 'Total pool' : 'Total disk')
        expect(wrapper.findAll('[data-row-density]')).toHaveLength(0)
        await segment.trigger('keydown', {key: 'Escape'})
        expect(segment.attributes('aria-expanded')).toBe('false')
        wrapper.unmount()
    })
    it.each(['pool', 'root'] as const)('reports unavailable %s history', async kind => {
        const history = (_metric: string, receive: (reply: ServerMessage & {type: 'host_history_error'}) => void) => {
            receive({type: 'host_history_error', v: PROTOCOL_VERSION, request_id: 'r', message: 'failed'})
            return () => {}
        }
        const wrapper = mount(HostBar, {props: {host, history}, attachTo: document.body})
        await wrapper.get(`[data-kind="${kind}"]`).trigger('click')
        expect(wrapper.get('.load-history').text()).toBe(`${kind === 'pool' ? 'Pool' : 'Disk'} history unavailable`)
        wrapper.unmount()
    })
    it('opens swap history with its capacity and no ranked rows', async () => {
        const metrics: string[] = []
        const history = (metric: string, receive: (reply: ServerMessage & {type: 'host_history'}) => void) => {
            metrics.push(metric)
            receive({type: 'host_history', v: PROTOCOL_VERSION, request_id: 'seed', metric, samples: [{at: at(0), value: 3}], cpus: [], capacity_bytes: [{at: at(0), value: 8}], now: at(1)})
            return () => {}
        }
        const wrapper = mount(HostBar, {props: {host, history}, attachTo: document.body})
        const swap = wrapper.get('[data-kind="swap"]')
        await swap.trigger('keydown', {key: 'Enter'})
        expect(metrics).toEqual(['swap'])
        expect(swap.attributes('aria-expanded')).toBe('true')
        expect(swap.attributes('aria-controls')).toBe(wrapper.get('.host-popover').attributes('id'))
        expect(wrapper.get('.load-history-cpus-label').text()).toBe('Total swap')
        expect(wrapper.findAll('[data-row-density]')).toHaveLength(0)
        await swap.trigger('keydown', {key: 'Escape'})
        expect(swap.attributes('aria-expanded')).toBe('false')
        wrapper.unmount()
    })
    it('shows swap errors and the empty state on successive openings', async () => {
        let count = 0
        const history = (metric: string, receive: (reply: ServerMessage & ({type: 'host_history'} | {type: 'host_history_error'})) => void) => {
            count++
            if (count === 1) receive({type: 'host_history_error', v: PROTOCOL_VERSION, request_id: 'r', message: 'failed'})
            else receive({type: 'host_history', v: PROTOCOL_VERSION, request_id: 'r', metric, samples: [], cpus: [], capacity_bytes: [], now: at(1)})
            return () => {}
        }
        const wrapper = mount(HostBar, {props: {host, history}, attachTo: document.body})
        const swap = wrapper.get('[data-kind="swap"]')
        await swap.trigger('click')
        expect(wrapper.get('.load-history').text()).toBe('Swap history unavailable')
        await swap.trigger('click')
        await swap.trigger('keydown', {key: ' '})
        expect(wrapper.get('.load-history').text()).toBe('Collecting history…')
        await swap.trigger('blur', {relatedTarget: document.body})
        expect(wrapper.find('.host-popover').exists()).toBe(false)
        wrapper.unmount()
    })
    it('says the load history is unavailable when the request is refused', async () => {
        const {dashboard, requests, deliver} = connected()
        const wrapper = mount(HostBar, {props: {host}, attachTo: document.body, global: {provide: {[DASHBOARD]: dashboard}}})
        await wrapper.get('[data-kind="load"]').trigger('click')
        deliver({type: 'host_history_error', v: PROTOCOL_VERSION, request_id: requests()[0]!.request_id, message: 'History unavailable'})
        await flushPromises()
        const box = wrapper.get('.host-popover .load-history')
        expect(box.text()).toBe('Load history unavailable')
        expect(box.attributes('aria-busy')).toBeUndefined()
        expect(box.find('svg').exists()).toBe(false)
        wrapper.unmount()
    })
    it('ignores a reply to an earlier opening of the popover', async () => {
        // A source that cannot cancel: its late replies still arrive.
        const receivers: ((reply: ServerMessage & {type: 'host_history'}) => void)[] = []
        const history = (_metric: string, receive: (reply: ServerMessage & {type: 'host_history'}) => void) => { receivers.push(receive); return () => {} }
        const reply = (value: number) => ({type: 'host_history' as const, v: PROTOCOL_VERSION, request_id: 'r', metric: 'load1', samples: [{at: at(0), value}, {at: at(1), value}], cpus: [], now: at(1)})
        const wrapper = mount(HostBar, {props: {host, history}, attachTo: document.body})
        const load = wrapper.get('[data-kind="load"]')
        await load.trigger('click')
        await load.trigger('click')
        receivers[0]!(reply(3))
        await flushPromises()
        expect(wrapper.find('.load-history').exists()).toBe(false)
        await load.trigger('click')
        expect(receivers).toHaveLength(2)
        receivers[0]!(reply(3))
        await flushPromises()
        expect(wrapper.get('.load-history').attributes('aria-busy')).toBe('true')
        receivers[1]!(reply(5))
        await flushPromises()
        expect(wrapper.get('.load-history').attributes('aria-busy')).toBeUndefined()
        expect(wrapper.find('.load-history-line').exists()).toBe(true)
        wrapper.unmount()
    })
    it('ends the chart at the host clock of the reply and colours it by the load level', async () => {
        const busy: HostStatus = {segments: host.segments.map(seg => seg.kind === 'load' ? {...seg, level: 'crit'} : seg)}
        // The last sample is at 10:01 UTC; the host's clock reads 12:01, two of the twelve hours later.
        const history = (metric: string, receive: (reply: ServerMessage & {type: 'host_history'}) => void) => {
            receive({type: 'host_history', v: PROTOCOL_VERSION, request_id: 'r', metric, samples: [{at: at(0), value: 1}, {at: at(1), value: 2}], cpus: [], now: new Date(Date.UTC(2026, 11, 15, 12, 1)).toISOString()})
            return () => {}
        }
        const wrapper = mount(HostBar, {props: {host: busy, history}, attachTo: document.body})
        await wrapper.get('[data-kind="load"]').trigger('click')
        const xs = [...wrapper.get('.load-history-line').attributes('d')!.matchAll(/[ML](-?[\d.]+),/g)].map(m => Number(m[1]))
        expect(xs.at(-1)).toBeCloseTo(100 - 100 / 6, 5)
        expect(wrapper.get('.load-history').attributes('data-level')).toBe('crit')
        wrapper.unmount()
    })
    it.each([['ahead', 10], ['behind', -10]])('keeps the chart on the host clock with the browser clock %s by ten minutes', async (_name, minutes) => {
        // Samples up to the host's now (12:00 UTC); the browser's Date.now() is skewed.
        const hostNow = Date.UTC(2026, 11, 15, 12, 0)
        const samples = [0, 1, 2].map(i => ({at: new Date(hostNow - (2 - i) * 30_000).toISOString(), value: 1 + i}))
        const history = (metric: string, receive: (reply: ServerMessage & {type: 'host_history'}) => void) => {
            receive({type: 'host_history', v: PROTOCOL_VERSION, request_id: 'r', metric, samples, cpus: [{at: samples[0]!.at, value: 8}], now: new Date(hostNow).toISOString()})
            return () => {}
        }
        vi.useFakeTimers({toFake: ['Date']})
        vi.setSystemTime(hostNow + minutes * 60_000)
        try {
            const wrapper = mount(HostBar, {props: {host, history}, attachTo: document.body})
            await wrapper.get('[data-kind="load"]').trigger('click')
            const xs = [...wrapper.get('.load-history-line').attributes('d')!.matchAll(/[ML](-?[\d.]+),/g)].map(m => Number(m[1]))
            expect(xs.at(-1)).toBeCloseTo(100, 5)
            expect(xs.every(x => x >= 0 && x <= 100)).toBe(true)
            wrapper.unmount()
        } finally {
            vi.useRealTimers()
        }
    })
    it.each(['close', 'disconnect', 'metric loss'] as const)('rejects an outstanding memory reply after %s', async reason => {
        const {dashboard, requests, deliver, setConnected} = connected()
        const wrapper = mount(HostBar, {props: {host}, attachTo: document.body, global: {provide: {[DASHBOARD]: dashboard}}})
        const memory = () => wrapper.get('[data-kind="mem"]')
        const deliverSample = (request_id: string, value: number) => deliver({type: 'host_history', v: PROTOCOL_VERSION,
            request_id, metric: 'memory', samples: [{at: at(0), value: value * 2 ** 30}], cpus: [], now: at(0)})
        try {
            await memory().trigger('click')
            const previous = requests()[0]!.request_id
            if (reason === 'close') await memory().trigger('keydown', {key: 'Escape'})
            if (reason === 'disconnect') setConnected(false)
            if (reason === 'metric loss') await wrapper.setProps({host: {segments: host.segments.filter(s => s.kind !== 'mem')}})

            deliverSample(previous, 99)
            await flushPromises()
            if (reason === 'disconnect') {
                expect(wrapper.get('.load-history').text()).toBe('Memory history unavailable')
                setConnected(true)
                await memory().trigger('click') // close the unavailable popover
            } else {
                expect(wrapper.find('[role="region"]').exists()).toBe(false)
                if (reason === 'metric loss') await wrapper.setProps({host})
            }
            await memory().trigger('click')
            deliverSample(previous, 99)
            await flushPromises()
            expect(memory().attributes('aria-expanded')).toBe('true')
            expect(wrapper.get('.load-history').attributes('aria-busy')).toBe('true')
            deliverSample(requests()[1]!.request_id, 4)
            await flushPromises()
            expect(wrapper.get('svg[role="img"]').attributes('aria-label')).toContain('peak 4.0 GiB')
        } finally {
            wrapper.unmount()
            dashboard.stop()
        }
    })
    it('requests memory on demand and inspects values against the capacity at the time', async () => {
        const {dashboard, requests, deliver} = connected()
        const wrapper = mount(HostBar, {props: {host}, attachTo: document.body, global: {provide: {[DASHBOARD]: dashboard}}})
        expect(requests()).toHaveLength(0)
        await wrapper.get('[data-kind="mem"]').trigger('click')
        expect(requests()).toEqual([expect.objectContaining({metric: 'memory'})])
        expect(wrapper.get('.load-history').attributes('aria-busy')).toBe('true')
        const gib = 2 ** 30
        deliver({type: 'host_history', v: PROTOCOL_VERSION, request_id: requests()[0]!.request_id, metric: 'memory',
            samples: [{at: at(0), value: 6 * gib}, {at: at(1), value: 8 * gib}], cpus: [],
            capacity_bytes: [{at: at(0), value: 16 * gib}, {at: at(1), value: 32 * gib}], now: at(1)})
        await flushPromises()
        const chart = wrapper.get('svg[role="img"]')
        expect(chart.attributes('aria-label')).toMatch(/^Host memory use, .*peak 8\.0 GiB.*32\.0 GiB total/)
        expect(wrapper.get('.load-history-cpus-label').text()).toBe('Total memory')
        await chart.trigger('focus')
        expect(wrapper.get('output').text()).toMatch(/^8\.0 GiB \(25%\) at /)
        await chart.trigger('keydown', {key: 'ArrowLeft'})
        expect(wrapper.get('output').text()).toMatch(/^6\.0 GiB \(38%\) at /)
        wrapper.unmount()
    })
})
