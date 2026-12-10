import {flushPromises, mount} from '@vue/test-utils'
import {afterEach, expect, it, vi} from 'vitest'
import {nextTick} from 'vue'
import {DASHBOARD, Dashboard} from '../dashboard'
import OutboxDialog from './OutboxDialog.vue'
import MountsDialog from './MountsDialog.vue'

const wrappers: ReturnType<typeof mount>[] = []
afterEach(() => { wrappers.splice(0).forEach(w => w.unmount()); vi.useRealTimers(); document.body.innerHTML = '' })

it('orders Outbox question choices with Cancel first and one primary last', async () => {
    const dashboard = new Dashboard(() => ({start() {}, stop() {}, send() {}}))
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

it('renders a sent record preview and its publication marks', async () => {
    const dashboard = new Dashboard(() => ({start() {}, stop() {}, send() {}}))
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
    dashboard.state.view = {seq: 1, gathered_at: '', columns: [], repos: [{prefix: 'alpha', containers: [{name: 'box', short_name: 'box', cells: [], state: 'Running', agent: null, phase: null, depth: 0, orchestrator: false, child_count: 0, child: null, card: {exceptions: {loose: false, loose_seconds_left: null, egress: [], mounts: [{kind: 'data', letter: 'd', attached: false, configured: true, seconds_left: null, level: 'off'}]}} as never}]}]}
    await nextTick()
    const before = views.mock.calls.length
    dashboard.state.view.repos[0].containers[0].card!.exceptions!.mounts[0].attached = true
    await nextTick()
    expect(views).toHaveBeenCalledTimes(before + 1)
})


it('queues rapid navigation and marks the latest intended row after replies', async () => {
    const dashboard = new Dashboard(() => ({start() {}, stop() {}, send() {}}))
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
