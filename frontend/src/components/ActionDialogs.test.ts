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

it('renders structured proposal rows and marks by checkbox', async () => {
    const dashboard = new Dashboard(() => ({start() {}, stop() {}, send() {}}))
    const key = ['box', 'pr/a.json', null, null]
    const views = vi.spyOn(dashboard, 'actionView').mockImplementation((_view, _name, receive) => {
        receive({type: 'action_view', v: 1, request_id: '1', rows: [], add: null, error: null, editor: {busy: null, question: null, rows: [{key, text: 'old', role: 'proposal', depth: 0, kind: 'pr', title: 'Review title', target: 'o/r#42', state: 'failed', markable: true, marked: false, expanded: false, has_children: true}], cursor: key, preview: [], status: [], abilities: {}, tab: 'outbox'} as never})
        return () => {}
    })
    const wrapper = mount(OutboxDialog, {props: {name: 'box', open: false}, attachTo: document.body, global: {provide: {[DASHBOARD]: dashboard}}})
    wrappers.push(wrapper)
    await wrapper.setProps({open: true})
    expect(document.body.textContent).toContain('PR')
    expect(document.body.textContent).toContain('o/r#42')
    expect(document.body.textContent).toContain('failed')
    const checkbox = document.body.querySelector('input[type="checkbox"]') as HTMLInputElement
    expect(checkbox).not.toBeNull()
    checkbox.click()
    expect(views.mock.calls.some(call => call[3]?.intent === 'mark')).toBe(true)
    const tree = document.body.querySelector('[aria-label="Outbox tree"]') as HTMLElement
    tree.dispatchEvent(new KeyboardEvent('keydown', {key: 'ArrowRight', bubbles: true}))
    expect(views.mock.calls.some(call => call[3]?.intent === 'expand')).toBe(true)
})

it('renders structured preview and sent record marks', async () => {
    const dashboard = new Dashboard(() => ({start() {}, stop() {}, send() {}}))
    const key = ['', 'sent', 1, null]
    vi.spyOn(dashboard, 'actionView').mockImplementation((_view, _name, receive) => {
        receive({type: 'action_view', v: 1, request_id: '1', rows: [], add: null, error: null, editor: {busy: null, question: null, rows: [{key, role: 'sent', depth: 0, url: 'https://example.com', sent: {timestamp: '2026-01-01', publisher: 'user', kind: 'issue/create', target: 'o/r#3', summary: 'Sent summary', withdrawn: 'container destroyed', uncertain: true}}], cursor: key, preview: [], structured_preview: {title: 'Preview title', kind: 'issue', target: 'o/r', proposal_id: 'issue/a', source: 'box', action_count: 1, comment_count: 1, state: 'pending', blocks: [{kind: 'comment', label: 'Action 0: comment', title: '', html: '<p>Body <strong>bold</strong></p>', comments: [{label: 'file.py:4', body: '<p>Comment text</p>'}]}]}, status: [], abilities: {}, tab: 'sent'} as never})
        return () => {}
    })
    const wrapper = mount(OutboxDialog, {props: {name: 'box', open: false}, attachTo: document.body, global: {provide: {[DASHBOARD]: dashboard}}})
    wrappers.push(wrapper)
    await wrapper.setProps({open: true})
    expect(document.body.textContent).toContain('Preview title')
    expect(document.body.querySelector('.outbox-preview section div strong')?.textContent).toBe('bold')
    expect(document.body.textContent).toContain('Action 0: comment')
    expect(document.body.textContent).toContain('from box')
    expect(document.body.textContent).toContain('Comment text')
    expect(document.body.textContent).toContain('Sent summary')
    expect(document.body.querySelector('[aria-label="Uncertain"]')?.textContent).toBe('?')
    expect(document.body.querySelector('[aria-label="Container destroyed or recreated"]')?.textContent).toBe('†')
    expect(document.body.querySelector('a[aria-label="Open published URL"]')?.getAttribute('href')).toBe('https://example.com')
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
