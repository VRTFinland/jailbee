import {flushPromises, mount} from '@vue/test-utils'
import {afterEach, expect, it, vi} from 'vitest'
import {nextTick} from 'vue'
import {DASHBOARD, Dashboard} from '../dashboard'
import OutboxDialog from './OutboxDialog.vue'
import MountsDialog from './MountsDialog.vue'

const wrappers: ReturnType<typeof mount>[] = []
afterEach(() => { wrappers.splice(0).forEach(w => w.unmount()); vi.useRealTimers(); document.body.innerHTML = '' })

it('does not reload an idle Outbox every two seconds', async () => {
    vi.useFakeTimers()
    const dashboard = new Dashboard(() => ({start() {}, stop() {}, send() {}}))
    const views = vi.spyOn(dashboard, 'actionView').mockImplementation((_view, _name, receive) => {
        receive({type: 'action_view', v: 1, request_id: '1', rows: [], add: null, error: null, editor: {busy: null, question: null, rows: [], preview: [], status: [], abilities: {}, tab: 'outbox'} as never})
        return () => {}
    })
    const wrapper = mount(OutboxDialog, {props: {name: 'box', open: false}, global: {provide: {[DASHBOARD]: dashboard}}})
    wrappers.push(wrapper)
    await wrapper.setProps({open: true})
    await vi.advanceTimersByTimeAsync(10000)
    expect(views.mock.calls.filter(call => call[3]?.intent === 'refresh')).toHaveLength(1)
    await vi.advanceTimersByTimeAsync(20000)
    expect(views.mock.calls.filter(call => call[3]?.intent === 'refresh')).toHaveLength(2)
})

it('shows a rendered Outbox preview once, with raw text available only as a fallback', async () => {
    const dashboard = new Dashboard(() => ({start() {}, stop() {}, send() {}}))
    let html: string | null = '<p>Preview body</p><pre data-mermaid><code>graph LR; A-->B</code></pre>'
    vi.spyOn(dashboard, 'actionView').mockImplementation((_view, _name, receive) => {
        receive({type: 'action_view', v: 1, request_id: '1', rows: [], add: null, error: null, editor: {busy: null, question: null, rows: [], preview: ['Preview body', 'graph LR; A-->B'], preview_html: html, status: [], abilities: {}, tab: 'outbox'} as never})
        return () => {}
    })
    const wrapper = mount(OutboxDialog, {props: {name: 'box', open: false}, attachTo: document.body, global: {provide: {[DASHBOARD]: dashboard}}})
    wrappers.push(wrapper)
    await wrapper.setProps({open: true})
    expect(document.querySelector('.outbox-preview')!.textContent!.match(/Preview body/g)).toHaveLength(1)
    expect(document.querySelector('.outbox-preview pre:not([data-mermaid])')).toBeNull()
    html = null
    await wrapper.setProps({open: false})
    await wrapper.setProps({open: true})
    expect(document.querySelector('.outbox-preview pre')!.textContent).toBe('Preview body\ngraph LR; A-->B')
})

it('keeps a mount disabled until its own started action finishes', async () => {
    const dashboard = new Dashboard(() => ({start() {}, stop() {}, send() {}}))
    const views = vi.spyOn(dashboard, 'actionView').mockImplementation((_view, _name, receive) => {
        receive({type: 'action_view', v: 1, request_id: '1', rows: [{kind: 'data', description: '', path: '/data', on: false, reason: null, action: {id: 'mount', label: 'Mount', section: '', danger: false}}] as never, add: null, error: null})
        return () => {}
    })
    let resolve!: (value: {entryId: number}) => void
    vi.spyOn(dashboard, 'runMenuItemTracked').mockImplementation(() => new Promise(r => { resolve = r }))
    const wrapper = mount(MountsDialog, {props: {name: 'box', open: false}, attachTo: document.body, global: {provide: {[DASHBOARD]: dashboard}}})
    wrappers.push(wrapper)
    await wrapper.setProps({open: true})
    let button = document.body.querySelector('[role="switch"]') as HTMLButtonElement
    button.click(); await nextTick()
    await wrapper.setProps({open: false})
    await wrapper.setProps({open: true})
    button = document.body.querySelector('[role="switch"]') as HTMLButtonElement
    expect(button.disabled).toBe(true)
    dashboard.state.actionEntries = [{entry_id: 8, argv: [], target: 'box', origin: '', state: 'done', finished: true}]
    await nextTick()
    expect(button.disabled).toBe(true)
    expect(views).toHaveBeenCalledTimes(2)
    resolve({entryId: 7}); await flushPromises()
    dashboard.state.actionEntries = [{entry_id: 7, argv: [], target: 'box', origin: '', state: 'running', finished: false}]
    await nextTick()
    expect(button.disabled).toBe(true)
    dashboard.state.actionEntries = [{entry_id: 7, argv: [], target: 'box', origin: '', state: 'done', finished: true}]
    await nextTick()
    expect(button.disabled).toBe(false)
    expect(views).toHaveBeenCalledTimes(3)
    dashboard.state.view = {seq: 1, gathered_at: '', columns: [], repos: [{prefix: 'alpha', containers: [{name: 'box', cells: [], state: 'Running', agent: null, phase: null, depth: 0, orchestrator: false, child_count: 0, child: null, card: {exceptions: {loose: false, loose_seconds_left: null, egress: [], mounts: [{kind: 'data', letter: 'd', attached: false, configured: true, seconds_left: null, level: 'off'}]}} as never}]}]}
    await nextTick()
    const before = views.mock.calls.length
    dashboard.state.view.repos[0].containers[0].card!.exceptions!.mounts[0].attached = true
    await nextTick()
    expect(views).toHaveBeenCalledTimes(before + 1)
})
