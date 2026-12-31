import {flushPromises, mount} from '@vue/test-utils'
import {afterEach, expect, it, vi} from 'vitest'
import {nextTick} from 'vue'
import {getByRole, queryByRole} from '@testing-library/dom'
import {container, repoGroup, snapshotOf} from '../test-builders'
import {DASHBOARD, Dashboard} from '../dashboard'
import {PROTOCOL_VERSION, type ClientMessage} from '../protocol'
import type {SocketHandlers} from '../socket'
import OutboxDialog from './OutboxDialog.vue'
import MountsDialog from './MountsDialog.vue'

const wrappers: ReturnType<typeof mount>[] = []
afterEach(() => { wrappers.splice(0).forEach(w => w.unmount()); vi.useRealTimers(); document.body.innerHTML = '' })

it('orders Outbox question choices with Cancel first and one primary last', async () => {
    const dashboard = new Dashboard(() => ({start() {}, stop() {}, send() {}}))
    dashboard.state.connected = true
    vi.spyOn(dashboard, 'actionView').mockImplementation((_view, _name, receive) => {
        receive({type: 'action_view', v: 1, request_id: '1', rows: [], add: null, error: null, editor: {
            busy: null, question: {title: 'Confirm', lines: [], choices: [['Publish', 'publish'], ['Publish as draft', 'draft'], ['Cancel', 'cancel']], default: 'publish'},
            rows: [], preview: [], status: [], abilities: {}, tab: 'outbox',
        } as never})
        return () => {}
    })
    const wrapper = mount(OutboxDialog, {props: {name: 'box', open: false}, attachTo: document.body, global: {provide: {[DASHBOARD]: dashboard}}})
    wrappers.push(wrapper)
    await wrapper.setProps({open: true})
    const buttons = [...document.body.querySelectorAll<HTMLButtonElement>('.ui-dialog-actions button')].filter(button => ['Cancel', 'Publish', 'Publish as draft'].includes(button.textContent ?? ''))
    expect(buttons.map(button => button.textContent)).toEqual(['Cancel', 'Publish as draft', 'Publish'])
    expect(buttons.filter(button => button.getAttribute('data-variant') === 'primary')).toHaveLength(1)
    expect(buttons.at(-1)?.getAttribute('data-variant')).toBe('primary')
})

it('does not reload an idle Outbox every two seconds', async () => {
    vi.useFakeTimers()
    const dashboard = new Dashboard(() => ({start() {}, stop() {}, send() {}}))
    dashboard.state.connected = true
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
    dashboard.state.connected = true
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

it('renders a sent record preview and its publication marks', async () => {
    const dashboard = new Dashboard(() => ({start() {}, stop() {}, send() {}}))
    dashboard.state.connected = true
    const key = ['', 'sent', 1, null]
    vi.spyOn(dashboard, 'actionView').mockImplementation((_view, _name, receive) => {
        receive({type: 'action_view', v: 1, request_id: '1', rows: [], add: null, error: null, editor: {busy: null, question: null, rows: [{key, role: 'sent', depth: 0, url: 'https://example.com', link_label: 'Issue #3 ↗', sent: {timestamp: '2026-01-01', publisher: 'user', kind: 'issue/create', target: 'o/r#3', summary: 'Sent summary', withdrawn: 'container destroyed', uncertain: true}}], cursor: key, preview: ['Published issue/create', 'Sent summary', 'https://example.com'], structured_preview: null, status: [], abilities: {}, tab: 'sent'} as never})
        return () => {}
    })
    const wrapper = mount(OutboxDialog, {props: {name: 'box', open: false}, attachTo: document.body, global: {provide: {[DASHBOARD]: dashboard}}})
    wrappers.push(wrapper)
    await wrapper.setProps({open: true})
    expect(document.body.querySelector('.outbox-preview pre')?.textContent).toBe('Published issue/create\nSent summary\nhttps://example.com')
    expect(document.body.querySelector('.outbox-preview .outbox-block')).toBeNull()
    expect(document.body.textContent).toContain('Sent summary')
    expect(document.body.querySelector('[aria-label="Uncertain"]')?.textContent?.trim()).toBe('?')
    expect(document.body.querySelector('[aria-label="Container destroyed or recreated"]')?.textContent?.trim()).toBe('†')
    expect(document.body.querySelector('a[href="https://example.com"]')?.textContent).toBe('Issue #3 ↗')
})

it('renders structured Markdown and review comments for a pending proposal', async () => {
    const dashboard = new Dashboard(() => ({start() {}, stop() {}, send() {}}))
    dashboard.state.connected = true
    const key = ['box', 'pr/a.json', null, null]
    vi.spyOn(dashboard, 'actionView').mockImplementation((_view, _name, receive) => {
        receive({type: 'action_view', v: 1, request_id: '1', rows: [], add: null, error: null, editor: {busy: null, question: null, rows: [{key, role: 'proposal', depth: 0, kind: 'pr', title: 'Preview title', markable: true}], cursor: key, preview: [], structured_preview: {title: 'Preview title', kind: 'pr', target: 'o/r#42', proposal_id: 'pr/a.json', source: 'box', action_count: 1, comment_count: 1, state: 'pending', blocks: [{kind: 'review', label: 'Action 0: review', title: '', html: '<p>Body <strong>bold</strong></p>', comments: [{label: 'file.py:4', body: '<p>Comment text</p>'}]}]}, status: [], abilities: {}, tab: 'outbox'} as never})
        return () => {}
    })
    const wrapper = mount(OutboxDialog, {props: {name: 'box', open: false}, attachTo: document.body, global: {provide: {[DASHBOARD]: dashboard}}})
    wrappers.push(wrapper)
    await wrapper.setProps({open: true})
    expect(document.body.textContent).toContain('Preview title')
    expect(document.body.querySelector('.outbox-preview section div strong')?.textContent).toBe('bold')
    expect(document.body.textContent).toContain('Action 0: review')
    expect(document.body.textContent).toContain('from box')
    expect(document.body.textContent).toContain('Comment text')
})

it('shows a rendered Outbox preview once, with raw text available only as a fallback', async () => {
    const dashboard = new Dashboard(() => ({start() {}, stop() {}, send() {}}))
    dashboard.state.connected = true
    const key = ['box', 'pr/a.json', null, null]
    let structured: unknown = {title: 'Preview title', kind: 'pr', target: 'o/r#42', proposal_id: 'pr/a', source: 'box', action_count: 1, comment_count: 0, state: 'pending', blocks: [{kind: 'comment', label: 'Action 0: comment', title: '', html: '<p>Preview body</p><pre data-mermaid><code>graph LR; A-->B</code></pre>', comments: []}]}
    vi.spyOn(dashboard, 'actionView').mockImplementation((_view, _name, receive) => {
        receive({type: 'action_view', v: 1, request_id: '1', rows: [], add: null, error: null, editor: {busy: null, question: null, rows: [], cursor: key, preview: ['Preview body', 'graph LR; A-->B'], structured_preview: structured, status: [], abilities: {}, tab: 'outbox'} as never})
        return () => {}
    })
    const wrapper = mount(OutboxDialog, {props: {name: 'box', open: false}, attachTo: document.body, global: {provide: {[DASHBOARD]: dashboard}}})
    wrappers.push(wrapper)
    await wrapper.setProps({open: true})
    const rendered = [...document.querySelectorAll('.outbox-preview .outbox-markdown')].map(node => node.textContent).join('\n')
    expect(rendered.match(/Preview body/g)).toHaveLength(1)
    expect(document.querySelector('.outbox-preview .outbox-markdown pre[data-mermaid] code')!.textContent).toBe('graph LR; A-->B')
    expect(document.querySelector('.outbox-preview pre:not([data-mermaid]):not(details pre)')).toBeNull()
    structured = null
    await wrapper.setProps({open: false})
    await wrapper.setProps({open: true})
    expect(document.querySelector('.outbox-preview .outbox-markdown')).toBeNull()
    expect(document.querySelector('.outbox-preview pre')!.textContent).toBe('Preview body\ngraph LR; A-->B')
})

const mountDialog = () => getByRole(document.body, 'dialog', {name: 'Mounts — box'})
const mountSwitch = (kind: string) => getByRole<HTMLButtonElement>(mountDialog(), 'switch', {name: `Mount ${kind}`})
const mountState = (attached: string[] = [], state = 'Running') => snapshotOf([repoGroup('alpha', container('box', 'alpha', {state, card: {exceptions: {
    loose: false, loose_seconds_left: null, egress: [], mounts: ['data', 'docs', 'aws'].map(kind => ({
        kind, letter: kind[0]!, attached: attached.includes(kind), configured: true, seconds_left: attached.includes(kind) ? 600 : null, level: attached.includes(kind) ? 'short' : 'off',
    })),
}}}))]).view
const mountAction = (verb: 'Mount' | 'Unmount', kind: string) => ({id: `${verb.toLowerCase()}-${kind}`, label: `${verb} ${kind}`, section: '', danger: false})

async function openMounts(dashboard = new Dashboard(() => ({start() {}, stop() {}, send() {}}))) {
    dashboard.state.connected = true
    dashboard.state.view = mountState()
    const views = vi.spyOn(dashboard, 'actionView').mockImplementation((_view, _name, receive) => {
        receive({type: 'action_view', v: 1, request_id: '1', rows: ['data', 'docs', 'aws'].map(kind => ({
            kind, description: `${kind} files`, path: `/${kind}`, on: false,
            mount: kind === 'aws' ? null : mountAction('Mount', kind),
            mount_reason: kind === 'aws' ? 'Mounting this kind is disabled by remote policy' : null,
            unmount: mountAction('Unmount', kind), unmount_reason: null,
        })) as never, add: null, error: null})
        return () => {}
    })
    const wrapper = mount(MountsDialog, {props: {name: 'box', open: false}, attachTo: document.body, global: {provide: {[DASHBOARD]: dashboard}}})
    wrappers.push(wrapper)
    await wrapper.setProps({open: true})
    return {dashboard, views, wrapper}
}

it('follows mounts attached and removed elsewhere without another view request or refresh button', async () => {
    const {dashboard, views} = await openMounts()
    expect(mountSwitch('data').getAttribute('aria-checked')).toBe('false')
    dashboard.state.view = mountState(['data', 'aws'])
    await nextTick()
    expect(mountSwitch('data').getAttribute('aria-checked')).toBe('true')
    expect(mountSwitch('aws').disabled).toBe(false)
    dashboard.state.view = mountState()
    await nextTick()
    expect(mountSwitch('data').getAttribute('aria-checked')).toBe('false')
    expect(mountSwitch('aws').disabled).toBe(true)
    expect(mountDialog().textContent).toContain('disabled by remote policy')
    expect(queryByRole(mountDialog(), 'button', {name: 'Refresh mounts'})).toBeNull()
    expect(views).toHaveBeenCalledTimes(1)
})

it('starts over for another container: neither its rows nor what was asked or failed there', async () => {
    const {dashboard, views, wrapper} = await openMounts()
    const tracked = vi.spyOn(dashboard, 'runMenuItemTracked')
    tracked.mockResolvedValueOnce({reason: 'Refused by the host'}).mockResolvedValueOnce({entryId: 7})
    mountSwitch('data').click()
    await flushPromises()
    mountSwitch('docs').click()
    await flushPromises()
    expect(mountDialog().textContent).toContain('Refused by the host')
    expect(mountSwitch('docs').disabled).toBe(true)
    const [state] = dashboard.state.view!.repos
    dashboard.state.view = {...dashboard.state.view!, repos: [{...state!, containers: [...state!.containers, {...state!.containers[0]!, name: 'crate', short_name: 'crate'}]}]}
    const answer = views.getMockImplementation()!
    let reply = () => {}
    views.mockImplementation((...asked) => { reply = () => { answer(...asked) }; return () => {} })
    await wrapper.setProps({name: 'crate'})
    const dialog = getByRole(document.body, 'dialog', {name: 'Mounts — crate'})
    expect(queryByRole(dialog, 'switch', {name: 'Mount data'})).toBeNull()
    expect(dialog.textContent).toContain('Loading mounts')
    reply()
    await nextTick()
    expect(getByRole<HTMLButtonElement>(dialog, 'switch', {name: 'Mount docs'}).disabled).toBe(false)
    expect(dialog.textContent).not.toContain('Refused by the host')
})

it('shows a running action toast for a mount offered only by the drawer, not a command dialog', async () => {
    vi.useFakeTimers()
    const sent: ClientMessage[] = []
    let socket!: SocketHandlers
    const dashboard = new Dashboard(handlers => {
        socket = handlers
        return {start() {}, stop() {}, send(message) { sent.push(message); return true }}
    })
    dashboard.start()
    socket.onConnectionChange?.(true)
    socket.onMessage({type: 'hello', v: PROTOCOL_VERSION, device_name: 'browser'})
    try {
        await openMounts(dashboard)
        mountSwitch('data').click()
        const request = sent.find(message => message.type === 'run_menu_item')!
        expect(request).toMatchObject({item_id: 'mount-data'})
        socket.onMessage({type: 'action_started', v: PROTOCOL_VERSION, request_id: request.request_id, entry_id: 7})
        socket.onMessage({type: 'action_state', v: PROTOCOL_VERSION, entries: [{
            entry_id: 7, argv: ['mount', 'data', 'box'], target: 'box', origin: 'web', state: 'running', finished: false,
        }]})
        vi.advanceTimersByTime(1000)
        expect(dashboard.state.pendingProgress).toBeNull()
        expect(dashboard.state.activeAction).toBeNull()
        expect(dashboard.state.toasts).toEqual([{entryId: 7, label: 'Mount data', kind: 'running', showOutput: true}])
    } finally {
        dashboard.stop()
    }
})

const mountEntry = (entry_id: number, status: number, error?: string) => ({
    entry_id, argv: ['mount', 'data', 'box'], target: 'box', origin: 'web',
    state: status === 0 ? 'done' : 'failed', finished: true, status, error,
})
const spinner = (kind: string) => queryByRole(mountDialog(), 'img', {name: `Updating ${kind}`})

it('keeps only pending kinds busy until live confirmation, even after action success', async () => {
    const {dashboard, views, wrapper} = await openMounts()
    const run = vi.spyOn(dashboard, 'runMenuItemTracked').mockResolvedValueOnce({entryId: 7}).mockResolvedValueOnce({entryId: 8}).mockResolvedValueOnce({entryId: 9})
    mountSwitch('data').click()
    await flushPromises()
    expect(spinner('data')).not.toBeNull()
    expect(mountSwitch('data').getAttribute('aria-checked')).toBe('true')
    expect(mountSwitch('data').disabled).toBe(true)
    expect(mountSwitch('docs').disabled).toBe(false)
    mountSwitch('docs').click()
    await flushPromises()
    expect(run.mock.calls.map(([id]) => id)).toEqual(['mount-data', 'mount-docs'])
    await wrapper.setProps({open: false})
    await wrapper.setProps({open: true})
    dashboard.state.actionEntries = [mountEntry(7, 0), mountEntry(8, 0)]
    await nextTick()
    expect(spinner('data')).not.toBeNull()
    expect(spinner('docs')).not.toBeNull()
    dashboard.state.view = mountState(['data'])
    await nextTick()
    expect(spinner('data')).toBeNull()
    expect(spinner('docs')).not.toBeNull()
    expect(mountSwitch('data').disabled).toBe(false)
    expect(mountSwitch('data').getAttribute('aria-checked')).toBe('true')
    expect(mountDialog().textContent).toContain('10 min left')
    mountSwitch('data').click()
    await flushPromises()
    expect(run.mock.lastCall?.[0]).toBe('unmount-data')
    dashboard.state.view = mountState(['docs'])
    await nextTick()
    expect(spinner('docs')).toBeNull()
    expect(spinner('data')).toBeNull()
    expect(mountSwitch('data').getAttribute('aria-checked')).toBe('false')
    expect(views).toHaveBeenCalledTimes(2)
})

it('reverts only the failed mount and lets the user retry from live state', async () => {
    const {dashboard, views} = await openMounts()
    const run = vi.spyOn(dashboard, 'runMenuItemTracked')
        .mockResolvedValueOnce({entryId: 7}).mockResolvedValueOnce({entryId: 8})
        .mockResolvedValueOnce({reason: 'Mount was refused'})
    mountSwitch('data').click()
    mountSwitch('docs').click()
    await flushPromises()
    dashboard.state.actionEntries = [mountEntry(7, 1, 'Mount source is missing'), mountEntry(8, 0)]
    await nextTick()
    expect(spinner('data')).toBeNull()
    expect(spinner('docs')).not.toBeNull()
    expect(mountSwitch('data').getAttribute('aria-checked')).toBe('false')
    expect(getByRole(mountDialog(), 'alert').textContent).toBe('Mount source is missing')
    expect(mountSwitch('data').disabled).toBe(false)
    mountSwitch('data').click()
    await flushPromises()
    expect(run.mock.lastCall?.[0]).toBe('mount-data')
    expect(mountSwitch('data').getAttribute('aria-checked')).toBe('false')
    expect(getByRole(mountDialog(), 'alert').textContent).toBe('Mount was refused')
    expect(views).toHaveBeenCalledTimes(1)
})


it('retains a failed mount result that arrives before the action ID, even when the target is observed', async () => {
    const {dashboard} = await openMounts()
    let identify!: (reply: {entryId: number}) => void
    vi.spyOn(dashboard, 'runMenuItemTracked').mockImplementation(() => new Promise(resolve => { identify = resolve }))
    mountSwitch('data').click()
    dashboard.state.actionEntries = [mountEntry(7, 1, 'Mount failed in the state service')]
    await nextTick()
    dashboard.state.view = mountState(['data'])
    await nextTick()
    expect(spinner('data')).not.toBeNull()
    identify({entryId: 7})
    await flushPromises()
    expect(spinner('data')).toBeNull()
    expect(mountSwitch('data').getAttribute('aria-checked')).toBe('true')
    expect(getByRole(mountDialog(), 'alert').textContent).toBe('Mount failed in the state service')
})

it('shows a late action failure even after live state confirms the mount', async () => {
    const {dashboard} = await openMounts()
    vi.spyOn(dashboard, 'runMenuItemTracked').mockResolvedValue({entryId: 7})
    mountSwitch('data').click()
    await flushPromises()
    dashboard.state.view = mountState(['data'])
    await nextTick()
    expect(spinner('data')).toBeNull()
    dashboard.state.actionEntries = [mountEntry(7, 1, 'Late mount failure')]
    await nextTick()
    expect(getByRole(mountDialog(), 'alert').textContent).toBe('Late mount failure')
})

it('ignores a stale reply after the container stops and a new request starts', async () => {
    const {dashboard} = await openMounts()
    let first!: (reply: {reason: string}) => void
    vi.spyOn(dashboard, 'runMenuItemTracked').mockImplementationOnce(() => new Promise(resolve => { first = resolve })).mockResolvedValueOnce({entryId: 8})
    mountSwitch('data').click()
    dashboard.state.view = mountState([], 'Stopped')
    await nextTick()
    dashboard.state.view = mountState()
    await nextTick()
    mountSwitch('data').click()
    await flushPromises()
    first({reason: 'Old refusal'})
    await flushPromises()
    expect(spinner('data')).not.toBeNull()
    expect(queryByRole(mountDialog(), 'alert')).toBeNull()
})

it('times out missing confirmation only after the mount command succeeds', async () => {
    vi.useFakeTimers()
    const {dashboard} = await openMounts()
    vi.spyOn(dashboard, 'runMenuItemTracked').mockResolvedValue({entryId: 7})
    mountSwitch('data').click()
    await nextTick()
    await vi.advanceTimersByTimeAsync(60_000)
    expect(spinner('data')).not.toBeNull()
    dashboard.state.actionEntries = [mountEntry(7, 0)]
    await nextTick()
    await vi.advanceTimersByTimeAsync(4_000)
    expect(spinner('data')).not.toBeNull()
    await vi.advanceTimersByTimeAsync(8_000)
    expect(spinner('data')).toBeNull()
    expect(mountSwitch('data').getAttribute('aria-checked')).toBe('false')
    expect(mountSwitch('data').disabled).toBe(false)
    expect(getByRole(mountDialog(), 'alert').textContent).toBe('Mount change was not confirmed. Showing current state.')
})

it.each(['Stopped', 'missing'])('drops stale pending mounts after the container becomes %s', async absence => {
    vi.useFakeTimers()
    const {dashboard} = await openMounts()
    vi.spyOn(dashboard, 'runMenuItemTracked').mockResolvedValue({entryId: 7})
    mountSwitch('data').click()
    await nextTick()
    dashboard.state.actionEntries = [mountEntry(7, 0)]
    await nextTick()
    expect(spinner('data')).not.toBeNull()
    dashboard.state.view = absence === 'Stopped' ? mountState([], 'Stopped') : snapshotOf([repoGroup('alpha')]).view
    await nextTick()
    expect(queryByRole(mountDialog(), 'switch', {name: 'Mount data'})).toBeNull()
    dashboard.state.view = mountState()
    await nextTick()
    expect(mountSwitch('data').disabled).toBe(false)
    await vi.advanceTimersByTimeAsync(12_000)
    expect(queryByRole(mountDialog(), 'alert')).toBeNull()
})

it('replaces switches with a notice when the open container stops or disappears', async () => {
    const {dashboard, views} = await openMounts()
    expect(mountSwitch('data')).toBeTruthy()
    dashboard.state.view = mountState([], 'Stopped')
    await nextTick()
    expect(getByRole(mountDialog(), 'status').textContent).toBe('Container is not running.')
    expect(queryByRole(mountDialog(), 'switch', {name: 'Mount data'})).toBeNull()
    dashboard.state.view = snapshotOf([repoGroup('alpha')]).view
    await nextTick()
    expect(getByRole(mountDialog(), 'status').textContent).toBe('Container is no longer available.')
    expect(queryByRole(mountDialog(), 'switch', {name: 'Mount data'})).toBeNull()
    expect(views).toHaveBeenCalledTimes(1)
})

it('queues rapid navigation and marks the latest intended row after replies', async () => {
    const dashboard = new Dashboard(() => ({start() {}, stop() {}, send() {}}))
    dashboard.state.connected = true
    const keys = ['a', 'b', 'c'].map(x => ['box', `pr/${x}.json`, null, null])
    const rows = keys.map(key => ({key, role: 'proposal', depth: 0, kind: 'pr', title: key[1], target: '', markable: true, marked: false, expanded: false, has_children: false}))
    const callbacks: ((reply: never) => void)[] = []
    const views = vi.spyOn(dashboard, 'actionView').mockImplementation((_view, _name, receive) => { callbacks.push(receive as (reply: never) => void); return () => {} })
    const reply = (index: number, cursor: unknown) => callbacks[index]({error: null, editor: {busy: null, question: null, rows, cursor, preview: [], status: [], abilities: {}, tab: 'outbox'}} as never)
    const wrapper = mount(OutboxDialog, {props: {name: 'box', open: false}, attachTo: document.body, global: {provide: {[DASHBOARD]: dashboard}}})
    wrappers.push(wrapper)
    await wrapper.setProps({open: true}); reply(0, keys[0]); await nextTick()
    const tree = document.body.querySelector('[aria-label="Outbox tree"]') as HTMLElement
    const scroll = vi.fn(); HTMLElement.prototype.scrollIntoView = scroll
    for (const key of ['ArrowDown', 'ArrowDown', ' ']) tree.dispatchEvent(new KeyboardEvent('keydown', {key, bubbles: true}))
    expect(scroll).not.toHaveBeenCalled()
    expect(views.mock.calls[1][3]?.key).toEqual(keys[1])
    reply(1, keys[1]); await nextTick(); await nextTick()
    expect(scroll).toHaveBeenCalled()
    expect(views.mock.calls[2][3]?.key).toEqual(keys[2])
    reply(2, keys[2]); await nextTick()
    expect(views.mock.calls[3][3]).toMatchObject({intent: 'mark', key: keys[2]})
})

it('keeps focused-row expansion and the next mark together before the server replies', async () => {
    const dashboard = new Dashboard(() => ({start() {}, stop() {}, send() {}}))
    dashboard.state.connected = true
    const keys = ['a', 'b'].map(x => ['box', `pr/${x}.json`, null, null])
    const rows = keys.map(key => ({key, role: 'proposal', depth: 0, kind: 'pr', title: key[1], markable: true, has_children: true}))
    const callbacks: ((reply: never) => void)[] = []
    const views = vi.spyOn(dashboard, 'actionView').mockImplementation((_view, _name, receive) => { callbacks.push(receive as (reply: never) => void); return () => {} })
    const reply = (index: number, cursor: unknown) => callbacks[index]({error: null, editor: {busy: null, question: null, rows, cursor, preview: [], status: [], abilities: {}, tab: 'outbox'}} as never)
    const wrapper = mount(OutboxDialog, {props: {name: 'box', open: false}, attachTo: document.body, global: {provide: {[DASHBOARD]: dashboard}}})
    wrappers.push(wrapper)
    await wrapper.setProps({open: true}); reply(0, keys[0]); await nextTick()
    const button = document.body.querySelectorAll<HTMLButtonElement>('.outbox-row-main')[1]!
    button.focus()
    button.dispatchEvent(new KeyboardEvent('keydown', {key: 'ArrowRight', bubbles: true}))
    const tree = document.body.querySelector<HTMLElement>('[aria-label="Outbox tree"]')!
    expect(document.activeElement).toBe(tree)
    tree.dispatchEvent(new KeyboardEvent('keydown', {key: ' ', bubbles: true}))
    expect(views.mock.calls[1][3]).toMatchObject({intent: 'expand', key: keys[1]})
    reply(1, keys[1]); await nextTick()
    expect(views.mock.calls[2][3]).toMatchObject({intent: 'mark', key: keys[1]})
})

it('phone preview deletes the previewed row while desktop keeps marked delete', async () => {
    const dashboard = new Dashboard(() => ({start() {}, stop() {}, send() {}}))
    dashboard.state.connected = true
    const a = ['box', 'pr/a.json', null, null], b = ['box', 'pr/b.json', null, null]
    const rows = [a, b].map((key, i) => ({key, role: 'proposal', depth: 0, kind: 'pr', title: key[1], target: '', markable: true, marked: i === 0, expanded: false, has_children: false}))
    const views = vi.spyOn(dashboard, 'actionView').mockImplementation((_view, _name, receive, options) => {
        receive({error: null, editor: {busy: null, question: null, rows, cursor: options?.key ?? a, preview: [], status: [], abilities: {delete: true}, tab: 'outbox'}} as never); return () => {}
    })
    const wrapper = mount(OutboxDialog, {props: {name: 'box', open: false}, attachTo: document.body, global: {provide: {[DASHBOARD]: dashboard}}})
    wrappers.push(wrapper); await wrapper.setProps({open: true})
    ;(document.body.querySelectorAll('.outbox-row-main')[1] as HTMLElement).click(); await nextTick()
    ;(document.body.querySelector('.outbox-phone-delete') as HTMLElement).click()
    expect(views.mock.calls.at(-1)?.[3]).toMatchObject({intent: 'delete-this', key: b})
    ;(document.body.querySelector('.outbox-list-delete') as HTMLElement).click()
    expect(views.mock.calls.at(-1)?.[3]?.intent).toBe('delete')
})
