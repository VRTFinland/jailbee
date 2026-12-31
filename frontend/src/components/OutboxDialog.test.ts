import {snapshotOf} from '../test-builders'
import {mount} from '@vue/test-utils'
import {afterEach, describe, expect, it, vi} from 'vitest'
import {nextTick} from 'vue'
import {DASHBOARD, Dashboard} from '../dashboard'
import type {OutboxKey, OutboxView} from '../protocol'
import OutboxDialog from './OutboxDialog.vue'
import outboxSource from './OutboxDialog.vue?raw'

const wrappers: ReturnType<typeof mount>[] = []
afterEach(() => { wrappers.splice(0).forEach(w => w.unmount()); document.body.innerHTML = ''; vi.useRealTimers() })

async function openOutbox(child?: 'action' | 'comment') {
    const dashboard = new Dashboard(() => ({start() {}, stop() {}, send() {}}))
    dashboard.state.connected = true
    const keys: OutboxKey[] = [['box', 'pr/a.json', null, null], ['box', 'pr/b.json', null, null]]
    const rows = keys.map((key, index) => ({key, role: 'proposal', depth: 0, text: '', kind: 'pr', title: index ? 'Second review' : 'First review', target: 'o/r#42', state: 'pending', markable: true, marked: false, expanded: false, has_children: true}))
    if (child) {
        keys[1] = ['box', 'pr/b.json', 0, child === 'comment' ? 0 : null]
        rows[1] = {...rows[1]!, key: keys[1], role: child, depth: child === 'comment' ? 2 : 1}
    }
    let cursor = keys[0]
    const views = vi.spyOn(dashboard, 'actionView').mockImplementation((_view, _name, receive, options) => {
        if (options?.intent === 'preview' && options.key) cursor = options.key
        if (options?.intent === 'mark' && options.key) {
            const row = rows.find(item => JSON.stringify(item.key) === JSON.stringify(options.key))
            if (row) row.marked = !row.marked
        }
        const markedCount = rows.filter(row => row.marked && row.role === 'proposal').length
        const editor: OutboxView = {repo: 'box', container_count: 1, pending_count: 2, sent_count: 0, marked_count: markedCount, publish_count: markedCount, busy: null, question: null, rows, cursor, preview: [], structured_preview: null, raw: false, status: [], abilities: {publish: true, create_pr: false, delete: true}, tab: 'outbox', title: 'Outbox'}
        receive({type: 'action_view', v: 1, request_id: '1', rows: [], add: null, error: null, editor: editor as never})
        return () => {}
    })
    const wrapper = mount(OutboxDialog, {props: {name: 'box', open: false}, attachTo: document.body, global: {provide: {[DASHBOARD]: dashboard}}})
    wrappers.push(wrapper)
    await wrapper.setProps({open: true})
    return {views, keys}
}

it('shows staged and sent relative times with exact tooltips in rows and previews', async () => {
    vi.useFakeTimers()
    vi.setSystemTime(new Date('2026-12-10T13:00:00Z'))
    const dashboard = new Dashboard(() => ({start() {}, stop() {}, send() {}}))
    dashboard.state.connected = true
    const key: OutboxKey = ['box', 'pr/a.json', null, null]
    const row = {key, role: 'proposal', depth: 0, text: '', kind: 'pr', title: 'Review', target: 'o/r#42', state: 'pending', markable: true, marked: false, expanded: false, has_children: false, created_at: '2026-12-10T12:00:00Z'}
    const view: OutboxView = {repo: 'box', container_count: 1, pending_count: 2, sent_count: 0, marked_count: 0, publish_count: 0, busy: null, question: null, rows: [row, {...row, key: ['box', 'pr/b.json', null, null], title: 'Undated', created_at: null}], cursor: key, preview: [], structured_preview: null, raw: false, status: [], abilities: {publish: true, create_pr: false, delete: true}, tab: 'outbox', title: 'Outbox'}
    const wrapper = mount(OutboxDialog, {props: {name: 'box', open: false, sample: view}, attachTo: document.body, global: {provide: {[DASHBOARD]: dashboard}}})
    wrappers.push(wrapper)
    await wrapper.setProps({open: true})
    await nextTick()
    const times = () => [...document.body.querySelectorAll('time')]
    expect(times().map(time => time.textContent)).toEqual(['1 hr ago', '1 hr ago'])
    expect(times().every(time => time.title === new Date(row.created_at).toLocaleString())).toBe(true)
    expect(document.body.querySelectorAll('[role="treeitem"]')[1]!.querySelector('time')).toBeNull()
    const sent = {...row, role: 'sent', sent: {timestamp: '2026-12-03T13:00:00Z', publisher: 'user', kind: 'pr/review', target: 'o/r#42', summary: 'Sent', withdrawn: null, uncertain: false}}
    await wrapper.setProps({open: false})
    await wrapper.setProps({sample: {...view, tab: 'sent', rows: [sent]}, open: true})
    await nextTick()
    expect(times().map(time => time.textContent)).toEqual([new Date(sent.sent.timestamp).toLocaleDateString(), new Date(sent.sent.timestamp).toLocaleDateString()])
    expect(times().every(time => time.title === new Date(sent.sent.timestamp).toLocaleString())).toBe(true)
    const child = {...row, key: ['box', 'pr/a.json', 0, 0] as OutboxKey, role: 'comment', depth: 2, created_at: null}
    await wrapper.setProps({open: false})
    await wrapper.setProps({sample: {...view, rows: [row, child], cursor: child.key}, open: true})
    await nextTick()
    expect(times().map(time => time.textContent)).toEqual(['1 hr ago', '1 hr ago'])
    expect(times()[1]!.title).toBe(new Date(row.created_at).toLocaleString())
})

it('resets the preview and highlights a published Sent row on a server tab change', async () => {
    const {views} = await openOutbox()
    const pending = views.getMockImplementation()!
    document.body.querySelector<HTMLButtonElement>('.outbox-row-main')!.click()
    await nextTick()
    expect(document.body.querySelector('.outbox-content')?.getAttribute('data-preview')).toBe('true')
    const key: OutboxKey = ['', 'sent', 7, null]
    views.mockImplementation((_view, _name, receive) => {
        const row = {key, role: 'sent', depth: 0, text: '', kind: '', title: '', target: '', state: '', markable: false, marked: false, expanded: false, has_children: false, url: 'https://github.com/o/r/pull/42', link_label: 'PR #42 ↗', sent: {timestamp: '2026-12-10T12:00:00Z', publisher: 'user', kind: 'source/pr', target: 'o/r#42', summary: 'Created', withdrawn: null, uncertain: false}}
        const editor: OutboxView = {repo: 'box', container_count: 1, pending_count: 0, sent_count: 1, published_keys: [key], marked_count: 0, publish_count: 0, busy: null, question: null, rows: [row], cursor: key, preview: [], structured_preview: null, raw: false, status: [], abilities: {publish: true, create_pr: false, delete: true}, tab: 'sent', title: 'Outbox'}
        receive({type: 'action_view', v: 1, request_id: '1', rows: [], add: null, error: null, editor: editor as never})
        return () => {}
    })
    document.body.querySelector<HTMLButtonElement>('[aria-label="Refresh Outbox"]')!.click()
    await nextTick()
    await nextTick()
    expect(document.body.querySelector('.outbox-content')?.getAttribute('data-preview')).toBe('false')
    expect(document.body.querySelector('[data-published="true"] a')?.textContent).toBe('PR #42 ↗')
    expect(document.activeElement?.getAttribute('role')).toBe('tree')
    const sent = views.getMockImplementation()!
    const clickTab = (name: string) => [...document.body.querySelectorAll<HTMLButtonElement>('[role="tab"]')].find(tab => tab.textContent?.includes(name))!.click()
    views.mockImplementation(pending)
    clickTab('Pending')
    await nextTick()
    views.mockImplementation(sent)
    clickTab('Sent')
    await nextTick()
    expect(document.body.querySelector('[data-published="true"]')).toBeNull()
    expect(document.body.querySelector('a[href="https://github.com/o/r/pull/42"]')?.textContent).toBe('PR #42 ↗')
})

it('has one Publish button that counts marks or names the previewed proposal', async () => {
    const {views, keys} = await openOutbox()
    const publishButtons = () => document.body.querySelectorAll<HTMLButtonElement>('.outbox-list-publish button')
    expect(document.body.querySelector('.outbox-phone-publish, .outbox-desktop-publish')).toBeNull()
    expect(document.body.querySelector('.outbox-preview button')).toBeNull()
    const publish = publishButtons()[0]!
    expect(publish.textContent).toBe('Publish proposal')
    expect(publish.disabled).toBe(false)
    publish.click()
    expect(views.mock.calls.at(-1)?.[3]).toMatchObject({intent: 'publish', key: keys[0]})

    const checkboxes = document.body.querySelectorAll<HTMLInputElement>('.outbox-check input')
    checkboxes[0]!.click()
    await nextTick()
    expect(publish.textContent).toBe('Publish 1 proposal')
    checkboxes[1]!.click()
    await nextTick()
    expect(publish.textContent).toBe('Publish 2 proposals')
    publish.click()
    expect(views.mock.calls.at(-1)?.[3]).toMatchObject({intent: 'publish'})
    expect(document.body.textContent).not.toContain('Mark proposals to publish')
})

it('keeps Publish at the trailing edge with and without marked proposals', async () => {
    await openOutbox()
    const footer = document.body.querySelector<HTMLElement>('.outbox-footer')!
    const publish = footer.querySelector<HTMLElement>('.outbox-list-publish')!
    const style = document.createElement('style')
    style.textContent = outboxSource.match(/<style scoped>([\s\S]*?)<\/style>/)![1]!
    document.head.append(style)
    const check = () => {
        expect(footer.lastElementChild).toBe(publish)
        expect(getComputedStyle(publish).marginLeft).toBe('auto')
    }
    check()
    document.body.querySelector<HTMLInputElement>('.outbox-check input')!.click()
    await nextTick()
    check()
    expect(getComputedStyle(footer.querySelector<HTMLElement>('.outbox-marked')!).marginLeft).not.toBe('auto')
    style.remove()
})

it('keeps background refresh silent and shows progress for manual Refresh', async () => {
    vi.useFakeTimers()
    const {views} = await openOutbox()
    // Leave the background reply pending so its visible state can be inspected.
    let reply: (() => void) | undefined
    const respond = views.getMockImplementation()!
    views.mockImplementation((...args) => { reply = () => { respond(...args) }; return () => {} })
    const refresh = document.body.querySelector<HTMLButtonElement>('[aria-label="Refresh Outbox"]')!
    expect(refresh.getAttribute('aria-busy')).toBe('false')
    await vi.advanceTimersByTimeAsync(30_000)
    expect(views.mock.calls.at(-1)?.[3]?.intent).toBe('refresh')
    expect(refresh.getAttribute('aria-busy')).toBe('false')
    expect(document.body.querySelector('[aria-label="Reading the Outbox"]')).toBeNull()
    reply!()
    await nextTick()
    refresh.click()
    await nextTick()
    expect(refresh.getAttribute('aria-busy')).toBe('true')
    reply!()
    await nextTick()
    expect(refresh.getAttribute('aria-busy')).toBe('false')
})

it('joins a manual Refresh to a background read already in flight', async () => {
    vi.useFakeTimers()
    const {views} = await openOutbox()
    let reply: (() => void) | undefined
    const respond = views.getMockImplementation()!
    views.mockImplementation((...args) => { reply = () => { respond(...args) }; return () => {} })
    const refresh = document.body.querySelector<HTMLButtonElement>('[aria-label="Refresh Outbox"]')!
    await vi.advanceTimersByTimeAsync(30_000)
    const calls = views.mock.calls.length
    refresh.click()
    await nextTick()
    // The click shows the read in progress; it starts no second one.
    expect(refresh.getAttribute('aria-busy')).toBe('true')
    expect(views.mock.calls).toHaveLength(calls)
    reply!()
    await nextTick()
    expect(refresh.getAttribute('aria-busy')).toBe('false')
})

it('keeps a user-initiated error when a background read succeeds, and clears its own', async () => {
    vi.useFakeTimers()
    const {views} = await openOutbox()
    const respond = views.getMockImplementation()!
    let fail = true
    views.mockImplementation((view, name, receive, options) => {
        if (fail) { receive({type: 'action_view', v: 1, request_id: '1', rows: [], add: null, error: 'Mark failed', editor: null as never}); return () => {} }
        return respond(view, name, receive, options)
    })
    document.body.querySelectorAll<HTMLButtonElement>('.outbox-row-main')[0]!.dispatchEvent(new KeyboardEvent('keydown', {key: ' ', bubbles: true, cancelable: true}))
    await nextTick()
    const alert = () => document.body.querySelector('[role="alert"]')?.textContent ?? null
    await nextTick()
    expect(alert()).toBe('Mark failed')
    fail = false
    await vi.advanceTimersByTimeAsync(30_000)
    expect(views.mock.calls.at(-1)?.[3]?.intent).toBe('refresh')
    expect(alert()).toBe('Mark failed')
    // A background read's own error is cleared by the next background success.
    views.mockImplementation((view, name, receive, options) => {
        if (fail) { receive({type: 'action_view', v: 1, request_id: '1', rows: [], add: null, error: 'Outbox unreadable', editor: null as never}); return () => {} }
        return respond(view, name, receive, options)
    })
    document.body.querySelector<HTMLButtonElement>('[aria-label="Refresh Outbox"]')!.click()
    await nextTick()
    expect(alert()).toBeNull()
    fail = true
    await vi.advanceTimersByTimeAsync(30_000)
    expect(alert()).toBe('Outbox unreadable')
    fail = false
    await vi.advanceTimersByTimeAsync(30_000)
    expect(alert()).toBeNull()
})

it.each([[' ', 'mark'], ['Enter', 'preview']])('uses the focused row for %s rather than a different cursor row', async (key, intent) => {
    const {views, keys} = await openOutbox()
    const button = document.body.querySelectorAll<HTMLButtonElement>('.outbox-row-main')[1]!
    button.focus()
    expect(document.activeElement).toBe(button)
    button.dispatchEvent(new KeyboardEvent('keydown', {key, bubbles: true, cancelable: true}))
    expect(views.mock.calls.at(-1)?.[3]).toMatchObject({intent, key: keys[1]})
})

it.each([' ', 'Enter'])('leaves %s on a focused caret to its native toggle action', async key => {
    const {views, keys} = await openOutbox()
    const caret = document.body.querySelectorAll<HTMLButtonElement>('.outbox-caret')[1]!
    caret.focus()
    const before = views.mock.calls.length
    const event = new KeyboardEvent('keydown', {key, bubbles: true, cancelable: true})
    caret.dispatchEvent(event)
    expect(event.defaultPrevented).toBe(false)
    expect(views.mock.calls).toHaveLength(before)
    // jsdom does not synthesize the native keyboard click.
    caret.click()
    expect(views.mock.calls.at(-1)?.[3]).toMatchObject({intent: 'toggle', key: keys[1]})
})

it.each(['Tab', 'x'])('does not move the cursor for an unhandled %s on a different focused row', async key => {
    const {views} = await openOutbox()
    const tree = document.body.querySelector<HTMLElement>('[role="tree"]')!
    const activeId = tree.getAttribute('aria-activedescendant')
    const button = document.body.querySelectorAll<HTMLButtonElement>('.outbox-row-main')[1]!
    button.focus()
    const calls = views.mock.calls.length
    const event = new KeyboardEvent('keydown', {key, bubbles: true, cancelable: true})
    button.dispatchEvent(event)
    await nextTick()
    expect(tree.getAttribute('aria-activedescendant')).toBe(activeId)
    expect(views.mock.calls).toHaveLength(calls)
    expect(event.defaultPrevented).toBe(false)
})

it.each(['action', 'comment'] as const)('publishes the entire proposal of a previewed %s from the footer', async child => {
    const {views, keys} = await openOutbox(child)
    document.body.querySelectorAll<HTMLButtonElement>('.outbox-row-main')[1]!.click()
    await nextTick()
    const publish = document.body.querySelector<HTMLButtonElement>('.outbox-list-publish button')!
    expect(publish.textContent).toBe('Publish proposal')
    publish.click()
    expect(views.mock.calls.at(-1)?.[3]).toMatchObject({intent: 'publish', key: keys[1]})
})

describe('Publish button availability', () => {
    const hint = 'Mark proposals to publish'
    const hintEl = () => document.body.querySelector('.outbox-publish-hint')
    const mkRow = (key: OutboxKey | null, role: string, extra: object = {}) => ({key, role, depth: role === 'proposal' || role === 'header' ? 0 : 1, text: '', kind: 'pr', title: role, target: 'o/r#42', state: 'pending', markable: role !== 'header', marked: false, expanded: false, has_children: false, ...extra})
    const pa: OutboxKey = ['box', 'pr/a.json', null, null]
    const act: OutboxKey = ['box', 'pr/a.json', 0, null]
    async function mountSample(rows: object[], cursor: OutboxKey | null, counts: {marked_count?: number; publish_count?: number} = {}) {
        const dashboard = new Dashboard(() => ({start() {}, stop() {}, send() {}}))
        dashboard.state.connected = true
        const view = {repo: 'box', container_count: 1, pending_count: 1, sent_count: 0, marked_count: 0, publish_count: 0, busy: null, question: null, rows, cursor, preview: [], structured_preview: null, raw: false, status: [], abilities: {publish: true, create_pr: false, delete: true}, tab: 'outbox', title: 'Outbox', ...counts} as unknown as OutboxView
        const views = vi.spyOn(dashboard, 'actionView').mockImplementation((_view, _name, receive) => {
            receive({type: 'action_view', v: 1, request_id: '1', rows: [], add: null, error: null, editor: view as never})
            return () => {}
        })
        const wrapper = mount(OutboxDialog, {props: {name: 'box', open: false}, attachTo: document.body, global: {provide: {[DASHBOARD]: dashboard}}})
        wrappers.push(wrapper)
        await wrapper.setProps({open: true})
        return {views}
    }
    const publish = () => document.body.querySelector<HTMLButtonElement>('.outbox-list-publish button')!
    afterEach(() => { vi.unstubAllGlobals() })

    it('is disabled with the hint when only a header row is current and nothing is marked', async () => {
        // Header rows carry no key, so a header-only cursor is null.
        await mountSample([mkRow(null, 'header'), mkRow(pa, 'proposal')], null)
        expect(publish().disabled).toBe(true)
        expect(hintEl()?.textContent).toBe(hint)
    })

    it('is disabled with the hint when the cursor is on a sent row and nothing is marked', async () => {
        await mountSample([mkRow(pa, 'sent', {markable: false})], pa)
        expect(publish().disabled).toBe(true)
        expect(hintEl()?.textContent).toBe(hint)
    })

    it('is disabled with the hint when only actions are marked, though a proposal is under the cursor', async () => {
        await mountSample([mkRow(pa, 'proposal', {has_children: true}), mkRow(act, 'action', {marked: true})], pa, {marked_count: 1, publish_count: 0})
        expect(publish().disabled).toBe(true)
        expect(publish().textContent).toBe('Publish proposal')
        expect(hintEl()?.textContent).toBe(hint)
    })

    it('stays enabled without the hint when a proposal is under the cursor and nothing is marked', async () => {
        await mountSample([mkRow(pa, 'proposal')], pa)
        expect(publish().disabled).toBe(false)
        expect(hintEl()).toBeNull()
    })

    it('on a phone is disabled in the list without marks, and usable once the preview is open', async () => {
        vi.stubGlobal('matchMedia', (media: string) => ({matches: media === '(max-width: 699px)', media, addEventListener() {}, removeEventListener() {}}))
        const {views} = await mountSample([mkRow(pa, 'proposal')], pa)
        expect(publish().disabled).toBe(true)
        expect(hintEl()?.textContent).toBe(hint)
        document.body.querySelector<HTMLButtonElement>('.outbox-row-main')!.click()
        await nextTick()
        expect(publish().disabled).toBe(false)
        publish().click()
        expect(views.mock.calls.at(-1)?.[3]).toMatchObject({intent: 'publish', key: pa})
    })
})

it('keeps the footer Publish visible in the phone preview', () => {
    const css = outboxSource.match(/<style scoped>([\s\S]*?)<\/style>/)![1]!
    expect(css).not.toMatch(/outbox-footer\[data-preview="true"\][^{}]*outbox-list-publish[^{}]*\{\s*display:\s*none/)
})

it('announces cursor movement and expansion through the tree accessibility surface', async () => {
    await openOutbox()
    const tree = document.body.querySelector<HTMLElement>('[role="tree"]')!
    expect(tree).not.toBeNull()
    const rows = [...tree.querySelectorAll<HTMLElement>('[role="treeitem"]')]
    expect(rows).toHaveLength(2)
    expect(rows[0]!.getAttribute('aria-selected')).toBe('true')
    expect(rows[0]!.getAttribute('aria-expanded')).toBe('false')
    expect(tree.getAttribute('aria-activedescendant')).toBe(rows[0]!.id)
    tree.focus()
    tree.dispatchEvent(new KeyboardEvent('keydown', {key: 'ArrowDown', bubbles: true}))
    await nextTick()
    expect(tree.getAttribute('aria-activedescendant')).toBe(rows[1]!.id)
    expect(rows[1]!.getAttribute('aria-selected')).toBe('true')
    expect(rows[0]!.getAttribute('aria-selected')).toBe('false')
})


it.each([false, true])('checks and confirms publication in the footer (draft: %s)', async draft => {
    vi.useFakeTimers()
    const {views, keys} = await openOutbox()
    let phase: 'planning' | 'confirm' = 'planning'
    views.mockImplementation((_view, _name, receive) => {
        const editor = {repo: 'box', container_count: 1, pending_count: 2, sent_count: 0,
            marked_count: 2, publish_count: 2, busy: phase === 'planning' ? 'Checking 1 of 2…' : null,
            question: null, rows: [], cursor: keys[0], preview: [], structured_preview: null,
            raw: false, status: [], abilities: {publish: true, create_pr: false, delete: true},
            tab: 'outbox', title: 'Outbox', publish_confirmation: {phase, count: 2,
                breakdown: draft ? [['reply', 2]] : [['review', 1], ['new issue', 1]],
                draft, draft_fallback: !draft && phase === 'confirm', answer: draft ? 'draft' : 'publish',
                held_back: draft && phase === 'confirm' ? 2 : 0, lines: ['⚠ Check the foreign target']}}
        receive({type: 'action_view', v: 1, request_id: '1', rows: [], add: null, error: null, editor: editor as never})
        return () => {}
    })
    const refresh = document.body.querySelector<HTMLButtonElement>('[aria-label="Refresh Outbox"]')!
    const footer = () => document.body.querySelector('.outbox-footer')!
    refresh.click()
    await nextTick()
    expect(footer().querySelector('[role="status"]')?.textContent).toContain('Checking 1 of 2…')
    expect([...footer().querySelectorAll('button')].map(button => [button.textContent, button.disabled])).toEqual([['Cancel', false], ['Publish', true]])
    await nextTick()
    expect(document.activeElement).toBe(footer().querySelector('[data-publish-cancel]'))
    phase = 'confirm'
    await vi.advanceTimersByTimeAsync(2000)
    await nextTick()
    if (draft) {
        expect(footer().textContent).toContain('Publish 2 proposals in draft review mode?')
        expect(footer().textContent).toContain('2 replies')
        expect(footer().textContent).toContain('2 actions stay in the outbox.')
    } else {
        expect(footer().textContent).toContain('Publish 2 proposals to GitHub?')
        expect(footer().textContent).toContain('1 review, 1 new issue')
        expect(footer().textContent).toContain('Draft review unavailable; this will publish normally.')
    }
    expect(footer().textContent).toContain('Check the foreign target')
    expect(document.body.querySelectorAll('[role="dialog"]')).toHaveLength(1)
    const buttons = [...footer().querySelectorAll<HTMLButtonElement>('button')].slice(-2)
    expect(buttons.map(button => button.textContent)).toEqual(['Cancel', 'Publish'])
    expect(buttons[1]!.disabled).toBe(false)
    buttons[1]!.click()
    expect(views.mock.calls.at(-1)?.[3]).toMatchObject({intent: 'answer', value: draft ? 'draft' : 'publish'})
})


it('offers a split menu only when every marked proposal can be drafted', async () => {
    const {views, keys} = await openOutbox()
    let mixed = false
    let publish = true
    let count = 2
    views.mockImplementation((_view, _name, receive) => {
        const rows = keys.map((key, index) => ({key, role: 'proposal', marked: true,
            draftable: !index || !mixed, title: 'Review', depth: 0}))
        receive({type: 'action_view', v: 1, request_id: '1', rows: [], add: null, error: null,
            editor: {repo: 'box', container_count: 1, pending_count: 2, sent_count: 0, marked_count: 2,
                publish_count: count, rows, cursor: keys[0], preview: [], status: [],
                abilities: {publish, create_pr: true, delete: true}, tab: 'outbox'} as never})
        return () => {}
    })
    const refresh = document.body.querySelector<HTMLButtonElement>('[aria-label="Refresh Outbox"]')!
    const menu = () => document.body.querySelector('[aria-label="More publish options"]')
    refresh.click()
    await nextTick()
    expect(menu()).not.toBeNull()
    mixed = true
    refresh.click()
    await nextTick()
    expect(menu()).toBeNull()
    mixed = false
    publish = false
    refresh.click()
    await nextTick()
    expect(menu()).toBeNull()
    publish = true
    count = 3
    refresh.click()
    await nextTick()
    expect(menu()).toBeNull()
})

const previewWith = (extra: Record<string, unknown>) => ({title: 'T', kind: 'pr', target: 'o/r#42', proposal_id: 'pr/a', source: 'box', action_count: 1, comment_count: 0, state: 'pending', blocks: [{kind: 'comment', label: 'Action 0: comment', title: '', html: '<p>Body</p>', comments: [], state: 'sent', receipt: 'comment 99'}], attachments: [], uploads: [], ...extra})

async function openPreview(structured: unknown) {
    const dashboard = new Dashboard(() => ({start() {}, stop() {}, send() {}}))
    dashboard.state.connected = true
    const key = ['box', 'pr/a.json', null, null]
    vi.spyOn(dashboard, 'actionView').mockImplementation((_view, _name, receive) => {
        receive({type: 'action_view', v: 1, request_id: '1', rows: [], add: null, error: null, editor: {busy: null, question: null, rows: [], cursor: key, preview: ['Plain text'], structured_preview: structured, status: [], abilities: {}, tab: 'outbox'} as never})
        return () => {}
    })
    const wrapper = mount(OutboxDialog, {props: {name: 'box', open: false}, attachTo: document.body, global: {provide: {[DASHBOARD]: dashboard}}})
    wrappers.push(wrapper)
    await wrapper.setProps({open: true})
    return document.body.querySelector<HTMLElement>('.outbox-preview')!
}

it('has no details section and shows action state and receipt in the action meta line', async () => {
    const preview = await openPreview(previewWith({}))
    expect(preview.querySelector('details')).toBeNull()
    expect(preview.textContent).not.toContain('Full details')
    expect(preview.textContent).not.toContain('Plain text')
    const meta = preview.querySelector('.outbox-block .outbox-meta')!
    expect(meta.textContent).toContain('sent')
    expect(meta.textContent).toContain('comment 99')
})

it('shows an Attachments block only when there are attachments or uploads', async () => {
    expect((await openPreview(previewWith({}))).textContent).not.toContain('Attachments')
    wrappers.splice(0).forEach(w => w.unmount()); document.body.innerHTML = ''
    const preview = await openPreview(previewWith({
        attachments: [{id: 'img', name: 'chart.png', content_type: 'image/png', size: 123, sha256: 'abc123', uses: ['action 1 line 3']}],
        uploads: [{blob: 'b1', host: 'github.com', repository_id: 7, state: 'uploaded', url: 'https://example.test/c.png'}],
    }))
    const block = preview.querySelector('.outbox-attachments')!
    expect(block.querySelector('h4, strong')!.textContent).toBe('Attachments')
    for (const text of ['img', 'chart.png', 'image/png', '123', 'abc123', 'action 1 line 3', 'github.com', '7', 'uploaded', 'https://example.test/c.png']) expect(block.textContent).toContain(text)
})

it('publishes nothing while the state is only the last known one, and keeps the dialog', async () => {
    const dashboard = new Dashboard(() => ({start() {}, stop() {}, send() {}}))
    dashboard.state.connected = true
    dashboard.state.view = snapshotOf([], {stale: 'waiting for the state service'}).view
    const key = ['box', 'pr/a.json', null, null]
    vi.spyOn(dashboard, 'actionView').mockImplementation((_view, _name, receive) => {
        receive({type: 'action_view', v: 1, request_id: '1', rows: [], add: null, error: null, editor: {busy: null, question: null, rows: [{key, role: 'proposal', depth: 0, kind: 'pr', title: 'T', markable: true, marked: true}], cursor: key, marked_count: 1, publish_count: 1, preview: [], structured_preview: null, status: [], abilities: {publish: true, delete: true}, tab: 'outbox'} as never})
        return () => {}
    })
    const wrapper = mount(OutboxDialog, {props: {name: 'box', open: false}, attachTo: document.body, global: {provide: {[DASHBOARD]: dashboard}}})
    wrappers.push(wrapper)
    await wrapper.setProps({open: true})
    const button = (label: string) => [...document.body.querySelectorAll<HTMLButtonElement>('.outbox-footer button')].find(b => b.textContent!.includes(label))!
    expect(button('Publish').disabled).toBe(true)
    expect(button('Delete').disabled).toBe(true)
    expect(document.body.textContent).toContain('waiting for the state service')
    dashboard.state.view = snapshotOf([]).view
    await nextTick()
    expect(button('Publish').disabled).toBe(false)
})
