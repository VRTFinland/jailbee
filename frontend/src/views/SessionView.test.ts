import {seedContextMenus} from "../test-data/contextMenus"
import {enableAutoUnmount, flushPromises, mount} from "@vue/test-utils"
import {getByRole, queryByRole} from "@testing-library/dom"
import {afterEach, beforeEach, describe, expect, it, vi} from "vitest"
import {createMemoryHistory} from "vue-router"
import {defineComponent, h, type Component} from "vue"
import {Dashboard, DASHBOARD} from "../dashboard"
import {setToken} from "../api"
import type {TranscriptView} from "../protocol"
import {createAppRouter} from "../router"
import {withDashboardMode} from "../test-http"
import {reloadSettings, updateSettings} from "../settings"
import {container, repoGroup, snapshotOf} from "../test-builders"
import {removeItem} from "../storage"
import SessionView from "./SessionView.vue"
import {readerShortcuts} from "../readerShortcuts"
import type {CardContext} from '../protocol'
import {CONTEXT_SAMPLES} from '../components/ui/context-samples'

enableAutoUnmount(afterEach)
const originalScrollIntoView = Object.getOwnPropertyDescriptor(Element.prototype, "scrollIntoView")

function jsonResponse(status: number, body: unknown): Response {
    return new Response(JSON.stringify(body), {
        status,
        headers: {"Content-Type": "application/json"},
    })
}

const transcript: TranscriptView = {
    offset: 0,
    session_id: "s-1",
    agent: "claude",
    title: "Fix the login bug",
    last_activity: "2026-11-01T10:05:00Z",
    models: ["claude-opus-5-5"],
    entries: [
        {kind: "user", id: "u1", timestamp: null, html: "<p>Fix it</p>", meta: false, label: null, expandable: false},
        {kind: "thinking", id: "t1", timestamp: null, redacted: false, model: "m"},
        {
            kind: "assistant",
            id: "a1",
            timestamp: null,
            html: "<h2>Plan</h2>",
            model: "claude-opus-5-5",
        },
        {
            kind: "tool_call",
            id: "c1",
            timestamp: null,
            call_id: "toolu_1",
            name: "Bash",
            summary: "Bash: pytest",
            model: "claude-opus-5-5",
        },
        {
            kind: "tool_result",
            id: "r1",
            timestamp: null,
            call_id: "toolu_1",
            html: "<pre>ok</pre>",
            truncated: false,
            full_length: 2,
            is_error: false,
        },
        {
            kind: "user",
            id: "u2",
            timestamp: null,
            html: "",
            meta: true,
            label: "Command: /clear",
            expandable: false,
        },
        {kind: "assistant", id: "a2", timestamp: null, html: "<p>Done.</p>", model: "claude-sonnet-5"},
    ],
}

async function mountSession(fetchMock: ReturnType<typeof vi.fn<typeof fetch>>, dashboard?: Dashboard, composer?: Component, container: string | null = 'box') {
    setToken("tok")
    vi.stubGlobal("fetch", withDashboardMode(async (input, init) => {
        const response = (await fetchMock(input, init)).clone()
        if (String(input).endsWith('/summary') && response.ok) {
            const body = await response.clone().json()
            if ('session_id' in body) return Response.json({...body, container})
        }
        return response
    }))
    const fixture = new Dashboard(() => ({start() {}, stop() {}, send() {}}))
    seedContextMenus(fixture)
    if (dashboard) Object.assign(dashboard.state, {globalActions: fixture.state.globalActions, actionMenus: fixture.state.actionMenus, ownSessionMenus: fixture.state.ownSessionMenus, repositoryMenus: fixture.state.repositoryMenus, menuSections: fixture.state.menuSections})
    const router = createAppRouter(createMemoryHistory())
    await router.push("/repos/alpha/sessions/claude/s-1")
    await router.isReady()
    const wrapper = mount(SessionView, {global: {plugins: [router], provide: dashboard ? {[DASHBOARD as symbol]: dashboard} : {}, stubs: composer ? {AgentComposer: composer} : {}}, attachTo: document.body})
    await flushPromises()
    return {wrapper, router}
}

it('distinguishes loading from a resolved fallback title and container', async () => {
    const view = {...transcript, title: 'Claude session', title_is_fallback: true}
    let resolve!: (response: Response) => void
    const pending = new Promise<Response>(done => { resolve = done })
    const {wrapper} = await mountSession(vi.fn<typeof fetch>(async () => (await pending).clone()))
    expect(wrapper.get('h1').text()).toBe('Loading…')
    expect(wrapper.get('.crumb-placeholder').text()).toBe('Loading…')
    expect(wrapper.find('.crumb-placeholder a').exists()).toBe(false)
    resolve(jsonResponse(200, view))
    await flushPromises()
    expect(wrapper.get('h1').text()).toContain('Claude session')
    expect(wrapper.get('h1').classes()).toContain('fallback-title')
    expect(wrapper.find('.crumb-placeholder').exists()).toBe(false)
})

it('renders a sent answer card followed by its message and pasted text', async () => {
    const view = {...transcript, entries: [{kind: 'user', id: 'combined', timestamp: null, html: '<p>Extra <strong>context</strong></p>', text: 'Q1: a', meta: false, label: null, expandable: false, answers: [{number: '1', source: null, value: 'a', note: null}], pasted: ['<pre>pasted detail</pre>']}]}
    const {wrapper} = await mountSession(vi.fn<typeof fetch>(async () => jsonResponse(200, view)))
    const entry = wrapper.get('.entry.user')
    expect(entry.text()).toContain('Q1')
    expect(entry.html()).toContain('<strong>context</strong>')
    expect(entry.text()).toContain('pasted detail')
})

it('a notification answer link reopens a hidden answer sheet in the current session', async () => {
    const view = {...transcript, chat: {available: true, code: 'available', message: ''}, entries: [{kind: 'assistant', id: 'q1', timestamp: null, model: 'm', html: '<p>Choose</p>', text: '❓ **Q1** - **Deploy**: Choose.\na) Canary'}]}
    const fetchMock = vi.fn<typeof fetch>(async () => jsonResponse(200, view))
    const {router, wrapper} = await mountSession(fetchMock)
    await wrapper.get('[aria-label="Hide composer"]').trigger('click')
    await flushPromises()
    expect(wrapper.find('.composer').classes()).toContain('collapsed')
    await router.push({query: {answers: '1'}})
    await flushPromises()
    expect(wrapper.find('.composer').classes()).not.toContain('collapsed')
    expect(wrapper.get('[aria-label="Show Q1 in conversation"]').isVisible()).toBe(true)
    expect(router.currentRoute.value.query.answers).toBeUndefined()
})

beforeEach(() => {
    localStorage.setItem("jailbee.composerExpanded", "1")
    document.body.innerHTML = ""
    removeItem("jailbee.readingPositions")
})

afterEach(() => {
    removeItem("jailbee.showThinking")
    removeItem("jailbee.readingPositions")
    updateSettings({displayProfile: "normal", showThinking: false, agentContext: "hidden", readerSpeed: "fast"})
    vi.unstubAllGlobals()
    vi.restoreAllMocks()
    if (originalScrollIntoView) Object.defineProperty(Element.prototype, "scrollIntoView", originalScrollIntoView)
    else Reflect.deleteProperty(Element.prototype, "scrollIntoView")
    // Unmount portalled dialogs before removing their DOM.
    // Auto-unmount runs after this hook.

})

describe("SessionView", () => {
    it("shows local times at turn starts and dates at day boundaries", async () => {
        const view: TranscriptView = {...transcript, entries: [
            {kind: 'user', id: 'u', timestamp: '2026-12-10T12:05:00', html: '<p>Hello</p>', meta: false, label: null, expandable: false},
            {kind: 'assistant', id: 'a', timestamp: '2026-12-10T12:06:00', html: '<p>First</p>', model: 'm'},
            {kind: 'tool_call', id: 'c', timestamp: '2026-12-10T12:07:00', call_id: 'c', name: 'Bash', summary: 'Bash', model: 'm'},
            {kind: 'assistant', id: 'b', timestamp: '2026-12-10T12:08:00', html: '<p>Continued</p>', model: 'm'},
            {kind: 'user', id: 'next', timestamp: '2026-12-11T09:05:00', html: '<p>Next</p>', meta: false, label: null, expandable: false},
            {kind: 'tool_call', id: 'first-tool', timestamp: '2026-12-11T09:06:00', call_id: 'first-tool', name: 'Bash', summary: 'Bash', model: 'm'},
            {kind: 'assistant', id: 'second-turn', timestamp: '2026-12-11T09:07:00', html: '<p>Second</p>', model: 'm'},
            {kind: 'user', id: 'no-time', timestamp: null, html: '<p>No time</p>', meta: false, label: null, expandable: false},
            {kind: 'assistant', id: 'missing', timestamp: null, html: '<p>Missing</p>', model: 'm'},
        ]}
        const {wrapper} = await mountSession(vi.fn<typeof fetch>(async () => jsonResponse(200, view)))
        expect(wrapper.get('#entry-u').element.previousElementSibling?.querySelector('time')?.textContent).toBe('12:05')
        expect(wrapper.get('#entry-u').find('time').exists()).toBe(false)
        expect(wrapper.get('#entry-a time').text()).toBe('12:06')
        expect(wrapper.get('#entry-a time').attributes('title')).toBe(new Date('2026-12-10T12:06:00').toLocaleString(undefined, {dateStyle: 'full', timeStyle: 'medium'}))
        expect(wrapper.get('#entry-c .tool-summary').attributes('title')).toBe(new Date('2026-12-10T12:07:00').toLocaleString(undefined, {dateStyle: 'full', timeStyle: 'medium'}))
        expect(wrapper.get('#entry-c').attributes('title')).toBeUndefined()
        expect(wrapper.get('#entry-c').find('time').exists()).toBe(false)
        expect(wrapper.get('#entry-b').find('time').exists()).toBe(false)
        expect(wrapper.get('#entry-next').element.previousElementSibling?.querySelector('time')?.textContent).toBe('09:05')
        expect(wrapper.get('#entry-first-tool').element.previousElementSibling?.textContent).toContain('m 09:06')
        expect(wrapper.get('#entry-first-tool').find('time').exists()).toBe(false)
        expect(wrapper.get('#entry-second-turn').find('time').exists()).toBe(false)
        expect(wrapper.get('#entry-missing').find('time').exists()).toBe(false)
        const dividers = wrapper.findAll('.date-divider')
        expect(dividers).toHaveLength(2)
        expect(dividers[0]!.text()).toBe(new Date('2026-12-10T12:05:00').toLocaleDateString(undefined, {weekday: 'short', year: 'numeric', month: 'short', day: 'numeric'}))
        expect(dividers[1]!.text()).toBe(new Date('2026-12-11T09:05:00').toLocaleDateString(undefined, {weekday: 'short', year: 'numeric', month: 'short', day: 'numeric'}))
        expect(dividers[1]!.element.nextElementSibling?.nextElementSibling?.id).toBe('entry-next')
    })
    it('labels a prose-led turn with an unknown model as Agent', async () => {
        const view: TranscriptView = {...transcript, entries: [
            {kind: 'assistant', id: 'reply', timestamp: '2026-12-11T09:10:00', html: '<p>Reply</p>', model: null},
        ]}
        const {wrapper} = await mountSession(vi.fn<typeof fetch>(async () => jsonResponse(200, view)))
        expect(wrapper.get('#entry-reply').text()).toContain('Agent 09:10')
    })
    it('divides at local midnight even when UTC stays on the same day', async () => {
        const originalTz = process.env.TZ
        try {
            process.env.TZ = 'Europe/Helsinki'
            expect(new Date('2026-12-10T21:30:00Z').getHours()).toBe(23)
            const view: TranscriptView = {...transcript, entries: [
                {kind: 'user', id: 'late', timestamp: '2026-12-10T21:30:00Z', html: '<p>Late</p>', meta: false, label: null, expandable: false},
                {kind: 'user', id: 'early', timestamp: '2026-12-10T22:30:00Z', html: '<p>Early</p>', meta: false, label: null, expandable: false},
            ]}
            const {wrapper} = await mountSession(vi.fn<typeof fetch>(async () => jsonResponse(200, view)))
            expect(wrapper.findAll('.date-divider')).toHaveLength(2)
        } finally {
            if (originalTz === undefined) delete process.env.TZ
            else process.env.TZ = originalTz
        }
    })
    it('marks a turn at visible thinking rather than later prose', async () => {
        updateSettings({showThinking: true})
        const view: TranscriptView = {...transcript, entries: [
            {kind: 'user', id: 'prompt', timestamp: null, html: '', meta: false, label: null, expandable: false},
            {kind: 'thinking', id: 'thought', timestamp: '2026-12-11T09:10:00', redacted: true, model: 'm'},
            {kind: 'assistant', id: 'reply', timestamp: '2026-12-11T09:11:00', html: '<p>Reply</p>', model: 'm'},
        ]}
        const {wrapper} = await mountSession(vi.fn<typeof fetch>(async () => jsonResponse(200, view)))
        expect(wrapper.get('#entry-thought').element.previousElementSibling?.textContent).toContain('m 09:10')
        expect(wrapper.get('#entry-reply').find('time').exists()).toBe(false)
    })
    it('shows a turn header for unstamped thinking and tool calls', async () => {
        updateSettings({showThinking: true})
        const view: TranscriptView = {...transcript, entries: [
            {kind: 'user', id: 'p1', timestamp: null, html: '', meta: false, label: null, expandable: false},
            {kind: 'thinking', id: 'thought', timestamp: null, redacted: true, model: 'm'},
            {kind: 'user', id: 'p2', timestamp: null, html: '', meta: false, label: null, expandable: false},
            {kind: 'tool_call', id: 'tool', timestamp: null, call_id: 'tool', name: 'Bash', summary: 'Bash', model: null},
            {kind: 'user', id: 'p3', timestamp: null, html: '', meta: false, label: null, expandable: false},
            {kind: 'assistant', id: 'reply-unknown', timestamp: null, html: '<p>Reply</p>', model: null},
        ]}
        const {wrapper} = await mountSession(vi.fn<typeof fetch>(async () => jsonResponse(200, view)))
        expect(wrapper.get('#entry-thought').element.previousElementSibling?.textContent?.trim()).toBe('m')
        expect(wrapper.get('#entry-tool').element.previousElementSibling?.textContent?.trim()).toBe('Agent')
        expect(wrapper.get('#entry-reply-unknown').text()).toContain('Agent')
    })
    it('shows all quota accounts without a current account when the session container is unknown', async () => {
        const dashboard = new Dashboard(() => ({start() {}, stop() {}, send() {}}))
        const row = {agent: 'claude', account: 'first', display_label: 'first', group: null, repos: ['alpha'], containers: ['box'], observed_at: new Date().toISOString(), windows: []}
        dashboard.state.view = {seq: 1, gathered_at: '', stale: false, stale_reason: null, columns: [], repos: [], quota: [row, {...row, agent: 'codex', account: 'second', display_label: 'second'}]}
        const {wrapper} = await mountSession(vi.fn<typeof fetch>(async () => jsonResponse(200, transcript)), dashboard, undefined, null)
        await wrapper.get('button.quota-limits').trigger('mouseenter')
        await flushPromises()
        const tip = document.querySelector('[data-quota-tooltip]')!
        expect(Array.from(tip.querySelectorAll('.compact-agent')).map(label => label.textContent)).toEqual(['claude', 'codex'])
        expect(tip.querySelector('.compact-label')).toBeNull()
        expect(tip.querySelector('[aria-current]')).toBeNull()
    })
    it.each([['claude', 'codex'], ['codex', 'claude'], [null, 'claude']])('uses the gathered account rather than display profile %s and refreshes on hover', async (profile, quotaAgent) => {
        const dashboard = new Dashboard(() => ({start() {}, stop() {}, send() {}}))
        const row = {agent: quotaAgent!, account: 'session-work', display_label: 'session-work', group: null, repos: ['alpha'], containers: [], observed_at: new Date().toISOString(), windows: [{name: 'seven_day', used_percentage: 42, resets_at: '2099-01-01T00:00:00Z'}]}
        dashboard.state.view = {seq: 1, gathered_at: '', stale: false, stale_reason: null, columns: [], repos: [
            {prefix: 'alpha', containers: [container('box', 'alpha', {card: {sessions: [{agent: 'claude', state: 'idle', activity_age_seconds: 5, session_id: 's-1', identity: 'unique', quota_account: [quotaAgent!, 'session-work', null]}]}})]},
        ], quota: [{...row, agent: quotaAgent === 'codex' ? 'claude' : 'codex', account: 'other-agent', display_label: 'other-agent', containers: ['box']}, {...row, account: 'other-box', display_label: 'other-box', containers: ['elsewhere']}, row]}
        const cancel = vi.fn()
        const refresh = vi.spyOn(dashboard, 'refreshQuota').mockReturnValue(cancel)
        const {wrapper, router} = await mountSession(vi.fn<typeof fetch>(async () => jsonResponse(200, {...transcript, profile})), dashboard)
        await wrapper.get('button.quota-limits').trigger('mouseenter')
        await flushPromises()
        const tip = document.querySelector('[data-quota-tooltip]')!
        expect(Array.from(tip.querySelectorAll('.compact-label')).map(label => label.textContent)).toEqual(['session-work', 'other-box'])
        expect(tip.querySelectorAll('.compact-agent')).toHaveLength(3)
        const current = tip.querySelectorAll('[aria-current="true"]')
        expect(current).toHaveLength(1)
        expect(current[0]!.textContent).toContain('session-work')
        expect(refresh).toHaveBeenCalledTimes(1)
        await router.push('/repos/alpha/sessions/claude/s-2')
        await flushPromises()
        expect(cancel).toHaveBeenCalled()
        expect(document.querySelector('[data-quota-tooltip]')).toBeNull()
    })
    it("uses only the current session's matching live state age in the status trigger", async () => {
        const dashboard = new Dashboard(() => ({start() {}, stop() {}, send() {}}))
        const session = {agent: "claude", session_id: "s-1", state: "busy", activity_age_seconds: 1, state_age_seconds: 181, identity: "unique" as const}
        dashboard.state.view = {seq: 1, gathered_at: "", stale: false, stale_reason: null, columns: [], repos: [
            {prefix: "other", containers: [container("other-box", "other", {card: {sessions: [{...session, state_age_seconds: 900}]}})]},
            {prefix: "alpha", containers: [container("alpha-box", "alpha", {card: {sessions: [
                {...session, agent: "codex", state_age_seconds: 700},
                {...session, session_id: "s-2", state_age_seconds: 600}, session,
            ]}})]},
        ]}
        await mountSession(vi.fn(async () => jsonResponse(200, {...transcript, agent_state: "busy"})), dashboard)
        const trigger = getByRole(document.body, "img", {name: "working · 3m"})
        expect(trigger.title).toBe("working · 3m")
        expect(document.querySelector('header [aria-label*="working"]')).toBeNull()
        dashboard.state.view.repos[1]!.containers[0]!.card!.sessions[2]!.state = "waiting"
        await flushPromises()
        // Front-page and transcript updates can arrive separately: never attach
        // the previous state's age to the newly received state.
        expect(getByRole(document.body, "img", {name: "working"}).title).toBe("working")
    })

    it("shows the followed session context and its prompt cache as a strip on the bottom panel, not in the title bar", async () => {
        let handler: ((entries: never[], chat: undefined, state: undefined, context: CardContext | null) => void) | undefined
        const view = {repos: [{containers: [{name: "c", card: {sessions: [{session_id: "s-1", cache_state: "cooling", cache_age_seconds: 250}]}}]}]}
        const dashboard = {state: {connected: true, view}, refreshQuota: () => () => {}, watchDraft: () => () => {}, watchSessionDrafts: () => () => {}, sendDraft: () => true, follow: vi.fn((_key, _offset, _mode, handlers) => { handler = handlers.onAppend; return () => {} })} as unknown as Dashboard
        const {wrapper} = await mountSession(vi.fn(async () => jsonResponse(200, transcript)), dashboard)
        expect(wrapper.find('[role="progressbar"]').exists()).toBe(false)
        handler?.([], undefined, undefined, CONTEXT_SAMPLES.normal)
        await flushPromises()
        const bar = wrapper.get('.agent-composer [role="progressbar"]')
        expect(wrapper.findAll('[role="progressbar"]')).toHaveLength(1)
        expect(wrapper.find('header [role="progressbar"], .title-bar [role="progressbar"]').exists()).toBe(false)
        expect(wrapper.find('button[aria-label="Context usage details"]').exists()).toBe(false)
        expect(bar.attributes('aria-valuenow')).toBe('62')
        expect(bar.attributes('data-cache')).toBe('cooling')
        expect(bar.attributes('data-level')).toBe('normal')
        expect(wrapper.get('.agent-composer .cache-icon b').text()).toBe('4')
        await bar.trigger('mouseenter')
        expect(document.getElementById(bar.attributes('aria-describedby')!)?.textContent?.replace(/\s+/g, ' ').trim()).toBe('Context 124k / 200k · 62 % · Normal Cache cooling · idle 4m 10s')
        await bar.trigger('mouseleave')
        handler?.([], undefined, undefined, CONTEXT_SAMPLES.pressure)
        await flushPromises()
        expect(bar.attributes('data-level')).toBe('pressure')
        handler?.([], undefined, undefined, CONTEXT_SAMPLES.optimizeNoWindow)
        await flushPromises()
        expect(wrapper.find('[role="progressbar"]').exists()).toBe(false)
    })
    it("shows followed shells on the activity lamp and keeps them until a later append changes them", async () => {
        let handler: ((entries: never[], chat: undefined, state: string | undefined, context: undefined, subagents: undefined, shells?: unknown[]) => void) | undefined
        const dashboard = {state: {connected: true, view: {repos: []}}, refreshQuota: () => () => {}, watchDraft: () => () => {}, watchSessionDrafts: () => () => {}, sendDraft: () => true, follow: vi.fn((_key, _offset, _mode, handlers) => { handler = handlers.onAppend; return () => {} })} as unknown as Dashboard
        const {wrapper} = await mountSession(vi.fn(async () => jsonResponse(200, {...transcript, agent_state: "busy"})), dashboard)
        handler?.([], undefined, undefined, undefined, undefined, [{task_id: "b1", kind: "background", description: "Run the suite", command: "uv run pytest", started_at: "2026-12-11T12:00:00Z", status: "running"}])
        await flushPromises()
        const lamp = () => wrapper.get('.agent-composer .activity-led')
        expect(lamp().attributes('aria-label')).toBe('working · 1 shell running')
        expect(lamp().find('.shell-ring').exists()).toBe(true)
        handler?.([], undefined, undefined, undefined, undefined, undefined)
        await flushPromises()
        expect(lamp().find('.shell-ring').exists()).toBe(true)
        handler?.([], undefined, undefined, undefined, undefined, [])
        await flushPromises()
        expect(lamp().find('.shell-ring').exists()).toBe(false)
    })
    it("lists a live prompt that is only a paste, or only answers, by its first line or answers, not as empty", async () => {
        let handler: ((entries: unknown[]) => void) | undefined
        const dashboard = {state: {connected: true, view: {repos: []}}, refreshQuota: () => () => {}, watchDraft: () => () => {}, watchSessionDrafts: () => () => {}, sendDraft: () => true, follow: vi.fn((_key, _offset, _mode, handlers) => { handler = handlers.onAppend; return () => {} })} as unknown as Dashboard
        await mountSession(vi.fn(async () => jsonResponse(200, transcript)), dashboard)
        handler?.([
            {kind: "user", id: "live-paste", timestamp: null, html: "", meta: false, label: null, expandable: false, pasted: ['<pre class="pasted-raw">\nTraceback (most recent call last):\n  File x</pre>']},
            {kind: "user", id: "live-answers", timestamp: null, html: "", meta: false, label: null, expandable: false, answers: [{number: "1", source: null, value: "Canary", note: null}]},
        ])
        await flushPromises()
        window.dispatchEvent(new KeyboardEvent('keydown', {key: 'j'}))
        await flushPromises()
        const jump = getByRole(document.body, 'dialog', {name: 'Quick settings'})
        expect(getByRole(jump, 'button', {name: 'Traceback (most recent call last):'})).toBeTruthy()
        expect(getByRole(jump, 'button', {name: 'Q1: Canary'})).toBeTruthy()
        expect(jump.textContent).not.toContain("(empty prompt)")
    })
    it("opens a server-marked container file in a drawer without leaving the transcript", async () => {
        const view = {...transcript, entries: [{kind: "assistant", id: "file", timestamp: null, model: null,
            html: '<p><a data-container-file="/home/dev/repo/spec.md" data-container="alpha-c" href="/#/repos/alpha/sessions/claude/s-1?file=%2Fhome%2Fdev%2Frepo%2Fspec.md">Read spec</a></p>'}]}
        const fetchMock = vi.fn<typeof fetch>(async input => String(input).includes('/files/entry')
            ? jsonResponse(200, {path: '/home/dev/repo/spec.md', kind: 'text', size: 18, mtime: 0, lines: ['&lt;script&gt;not HTML&lt;/script&gt;']})
            : jsonResponse(200, view))
        const {wrapper, router} = await mountSession(fetchMock)
        await wrapper.get('a[data-container-file]').trigger('click')
        await flushPromises()
        const dialog = getByRole(document.body, 'dialog', {name: '/home/dev/repo/spec.md'})
        expect(dialog.textContent).toContain('<script>not HTML</script>')
        expect(dialog.querySelector('script')).toBeNull()
        expect(router.currentRoute.value.name).toBe('session')
        expect(router.currentRoute.value.query.file).toBe('/home/dev/repo/spec.md')
        expect(wrapper.get('#entry-file').text()).toContain('Read spec')
    })

    it.each([
        ['not_found', 'File not found.'], ['permission_denied', 'Permission denied.'],
        ['too_large', 'This file exceeds the download size limit.'], ['container_stopped', 'Container stopped.'],
    ])('shows the typed %s file error', async (code, message) => {
        const view = {...transcript, entries: [{kind: 'assistant', id: 'file', timestamp: null, model: null,
            html: '<a data-container-file="/file" data-container="alpha-c" href="/#/repos/alpha/sessions/claude/s-1?file=/file">Open file</a>'}]}
        const fetchMock = vi.fn<typeof fetch>(async input => String(input).includes('/files/entry')
            ? jsonResponse(404, {detail: {code}}) : jsonResponse(200, view))
        const {wrapper} = await mountSession(fetchMock)
        await wrapper.get('a[data-container-file]').trigger('click')
        await flushPromises()
        // The always-rendered composer may show its own unavailable reason; scope to the file panel.
        expect(getByRole(getByRole(document.body, 'dialog'), 'alert').textContent).toBe(message)
    })

    it("renders an image-only user entry without an empty prose box", async () => {
        const view: TranscriptView = {...transcript, entries: [
            {kind: "user", id: "image", timestamp: null, html: "", meta: false, label: null, expandable: false, image: {offset: 0, block: 0, media_type: "image/png", size: 1, digest: "abc"}},
        ]}
        vi.stubGlobal("IntersectionObserver", class { observe() {} disconnect() {} })
        const {wrapper} = await mountSession(vi.fn(async () => jsonResponse(200, view)))
        const entry = wrapper.get("#entry-image")
        expect(entry.text()).toContain("Loading image")
        expect(entry.find(".prose").exists()).toBe(false)
        expect(entry.find(".transcript-attachments").exists()).toBe(false)
    })

    it("describes an orphan tool result image as a tool result", async () => {
        const view: TranscriptView = {...transcript, entries: [
            {kind: "tool_result", id: "orphan", timestamp: null, call_id: "missing", html: "", truncated: false, full_length: 0, is_error: false,
                images: [{offset: 0, block: 0, nested: 0, media_type: "image/png", size: 1, digest: "abc"}]},
        ]}
        vi.stubGlobal("IntersectionObserver", undefined)
        vi.stubGlobal("URL", {createObjectURL: () => "blob:image", revokeObjectURL: vi.fn()})
        const fetchMock = vi.fn<typeof fetch>(async input => String(input).includes("/images/")
            ? new Response(new Blob(["image"])) : jsonResponse(200, view))
        const {wrapper} = await mountSession(fetchMock)
        expect(wrapper.get("#entry-orphan img").attributes("alt")).toBe("Tool result image")
    })

    it("renders trailing uploaded files as inert filename chips", async () => {
        const path = "/tmp/jailbee-uploads/s-1/1732800000000000000-deadbeef-2026-report.txt"
        const view: TranscriptView = {...transcript, entries: [
            {kind: "user", id: "upload", timestamp: null, html: `<p>Read this</p><p>[attachment: ${path}]</p>`, meta: false, label: null, expandable: false},
        ]}
        const fetchMock = vi.fn<typeof fetch>(async () => jsonResponse(200, view))
        const {wrapper} = await mountSession(fetchMock)
        expect(wrapper.text()).toContain("Read this")
        expect(wrapper.text()).toContain("2026-report.txt")
        expect(wrapper.text()).not.toContain(path)
        expect(wrapper.find('a[href*="jailbee-uploads"]').exists()).toBe(false)
        expect(wrapper.find('.page img').exists()).toBe(false)
    })
    it("links an exact trailing source attachment to the session reader", async () => {
        const path = "/tmp/jailbee-uploads/s-1/123-deadbeef-note.txt"
        const marker = `[attachment: ${path}]`
        const view: TranscriptView = {...transcript, entries: [{kind: "user", id: "upload", timestamp: null, text: marker, html: `<p>${marker}</p>`, meta: false, label: null, expandable: false}]}
        const {wrapper} = await mountSession(vi.fn(async () => jsonResponse(200, view)))
        const link = wrapper.get('[aria-label="Attachments"] a')
        expect(link.text()).toBe("note.txt")
        expect(link.attributes("href")).toContain("attachment=")
        expect(link.attributes("href")).not.toContain("/api/")
    })

    it("keeps non-trailing and non-user attachment text literal while grouping consecutive uploads", async () => {
        const one = "/tmp/jailbee-uploads/s-1/123-deadbeef-123-notes.txt"
        const two = "/tmp/jailbee-uploads/s-1/456-1234abcd-photo.png"
        const line = (path: string) => `[attachment: ${path}]`
        const user = (id: string, html: string) => ({kind: "user" as const, id, timestamp: null, html, meta: false, label: null, expandable: false})
        const view: TranscriptView = {...transcript, entries: [
            user("only", `<p>${line(one)}\n${line(two)}</p>`),
            user("middle", `<p>${line(one)}\nkeep this</p>`),
            user("code", `<pre><code>${line(one)}</code></pre>`),
            {kind: "assistant", id: "assistant", timestamp: null, html: `<p>${line(one)}</p>`, model: "m"},
        ]}
        const {wrapper} = await mountSession(vi.fn(async () => jsonResponse(200, view)))
        const attachments = wrapper.get('[aria-label="Attachments"]')
        expect(attachments.text()).toContain("123-notes.txt")
        expect(attachments.text()).toContain("photo.png")
        expect(wrapper.text().split(line(one))).toHaveLength(4)
        expect(wrapper.findAll('[aria-label="Attachments"]')).toHaveLength(1)
    })

    it("keeps inline code literal before a trailing attachment", async () => {
        const code = "[attachment: /tmp/jailbee-uploads/s-1/111-aaaaaaaa-one.txt]"
        const upload = "[attachment: /tmp/jailbee-uploads/s-1/222-bbbbbbbb-two.txt]"
        const view: TranscriptView = {...transcript, entries: [{kind: "user", id: "u", timestamp: null, text: `\`${code}\`\n${upload}`, html: `<p><code>${code}</code>\n${upload}</p>`, meta: false, label: null, expandable: false}]}
        const {wrapper} = await mountSession(vi.fn(async () => jsonResponse(200, view)))
        expect(wrapper.get("code").text()).toBe(code)
        expect(wrapper.get('[aria-label="Attachments"]').text()).toBe("two.txt")
    })

    it("preserves underscores in filenames parsed as Markdown emphasis", async () => {
        const path = "/tmp/jailbee-uploads/s-1/123-deadbeef-_foo_bar_.txt"
        const view: TranscriptView = {...transcript, entries: [{kind: "user", id: "u", timestamp: null, text: `[attachment: ${path}]`, html: "<p>[attachment: /tmp/jailbee-uploads/s-1/123-deadbeef-<em>foo_bar</em>.txt]</p>", meta: false, label: null, expandable: false}]}
        const {wrapper} = await mountSession(vi.fn(async () => jsonResponse(200, view)))
        expect(wrapper.get('[aria-label="Attachments"]').text()).toBe("_foo_bar_.txt")
    })

    it("restores the draft per session after navigating away and back, and clears it on delivery", async () => {
        const view: TranscriptView = {...transcript, chat: {available: true, code: "available", message: ""}}
        const fetchMock = vi.fn(async (input: RequestInfo | URL) => String(input).endsWith("/messages") ? jsonResponse(200, {code: "delivered", message: ""}) : jsonResponse(200, view))
        const first = await mountSession(fetchMock)
        await first.wrapper.get("textarea").setValue("half written")
        first.wrapper.unmount()
        const second = await mountSession(fetchMock)
        expect((second.wrapper.get("textarea").element as HTMLTextAreaElement).value).toBe("half written")
        await second.router.push("/repos/alpha/sessions/claude/other")
        await flushPromises()
        expect((second.wrapper.get("textarea").element as HTMLTextAreaElement).value).toBe("")
        await second.router.push("/repos/alpha/sessions/claude/s-1")
        await flushPromises()
        expect((second.wrapper.get("textarea").element as HTMLTextAreaElement).value).toBe("half written")
        await second.wrapper.get('[aria-label="Send message"]').trigger("click")
        await flushPromises()
        second.wrapper.unmount()
        expect(Object.keys(localStorage).filter(key => key.includes("message-draft"))).toEqual([])
    })
    it("does not hold a reload for a typed or restored draft that browser storage keeps", async () => {
        const {hasUnsentWork} = await import('../reloadDrafts')
        const view: TranscriptView = {...transcript, chat: {available: true, code: "available", message: ""}}
        const first = await mountSession(vi.fn(async () => jsonResponse(200, view)))
        await first.wrapper.get("textarea").setValue("half written")
        expect(hasUnsentWork.value).toBe(false)
        first.wrapper.unmount()
        const second = await mountSession(vi.fn(async () => jsonResponse(200, view)))
        expect((second.wrapper.get("textarea").element as HTMLTextAreaElement).value).toBe("half written")
        expect(hasUnsentWork.value).toBe(false)
        await second.wrapper.get("textarea").setValue("")
        second.wrapper.unmount()
    })

    it("holds a reload for a draft browser storage refuses to keep", async () => {
        const {hasUnsentWork} = await import('../reloadDrafts')
        const setItem = vi.spyOn(Storage.prototype, "setItem").mockImplementation(() => { throw new DOMException("full", "QuotaExceededError") })
        const view: TranscriptView = {...transcript, chat: {available: true, code: "available", message: ""}}
        const {wrapper} = await mountSession(vi.fn(async () => jsonResponse(200, view)))
        await wrapper.get("textarea").setValue("not saved")
        expect(hasUnsentWork.value).toBe(true)
        await wrapper.get("textarea").setValue("")
        expect(hasUnsentWork.value).toBe(false)
        setItem.mockRestore()
        wrapper.unmount()
    })

    it("keeps the composer editable when chat is denied, with the reason, Copy and no answer button", async () => {
        const question = "❓ **Q1** - **Deploy**: Choose.\na) Canary\n➡️ a: Safe"
        const view: TranscriptView = {...transcript, chat: {available: false, code: "permission_denied", message: "Agent chat is disabled"}, entries: [{kind: "assistant", id: "question", timestamp: null, model: "m", html: "<p>Deploy: Choose.</p>", text: question}]}
        const {wrapper} = await mountSession(vi.fn(async () => jsonResponse(200, view)))
        expect(wrapper.text()).toContain("Deploy: Choose.")
        expect(wrapper.findComponent({name: "AgentComposer"}).exists()).toBe(true)
        expect(wrapper.find('.ui-field-error').exists()).toBe(false)
        expect(wrapper.get('[role="tooltip"]').text()).toBe('Agent chat is disabled')
        const field = queryByRole(wrapper.element, "textbox", {name: "Message agent"}) as HTMLTextAreaElement
        expect(field.disabled).toBe(false)
        expect(wrapper.find('[aria-label="Copy message"]').exists()).toBe(true)
        expect(wrapper.get('[aria-label="Send message"]').attributes("disabled")).toBeDefined()
        expect(wrapper.find('[aria-label="Answer questions"]').exists()).toBe(false)
    })

    it("keeps the message draft available while answers are open or folded", async () => {
        localStorage.setItem("jailbee.composerExpanded", "1")
        const view: TranscriptView = {...transcript, chat: {available: true, code: "available", message: ""}, entries: [{kind: "assistant", id: "question", timestamp: null, model: "m", html: "<p>Choose.</p>", text: "❓ **Q1** - **Deploy**: Choose.\na) Canary\n➡️ a: Safe"}]}
        const {wrapper} = await mountSession(vi.fn(async () => jsonResponse(200, view)))
        await wrapper.get('[aria-label="Write message"]').trigger('click')
        await wrapper.get('textarea').setValue('draft')
        await wrapper.get('[aria-label="Back to questions (1)"]').trigger('click')
        expect(queryByRole(wrapper.element, 'textbox', {name: 'Message agent'})).toBeNull()
        await wrapper.get('[aria-label="Write message"]').trigger('click')
        expect((wrapper.get('textarea').element as HTMLTextAreaElement).value).toBe('draft')
        localStorage.removeItem("jailbee.composerExpanded")
    })

    it("keeps questions answerable after a free message is delivered, including on reload", async () => {
        localStorage.clear()
        const view: TranscriptView = {...transcript, chat: {available: true, code: "available", message: ""}, entries: [{kind: "assistant", id: "question", timestamp: null, model: "m", html: "", text: "❓ **Q1** - **Deploy**: Choose.\na) Canary\n➡️ a: Safe"}]}
        const fetchMock = vi.fn<typeof fetch>(async (_input, init) => jsonResponse(200, init?.method === "POST" ? {code: "delivered", message: ""} : view))
        const {wrapper} = await mountSession(fetchMock)
        expect(wrapper.find('[aria-label="Answer questions"]').exists()).toBe(true)
        await wrapper.get('[aria-label="Write message"]').trigger("click")
        await wrapper.get('textarea').setValue("My own reply")
        expect(wrapper.text()).toContain('+ add answers to 1 question')
        await wrapper.get('textarea').trigger("keydown", {key: "Enter"})
        await flushPromises()
        const post = fetchMock.mock.calls.find(([input, init]) => init?.method === 'POST' && String(input).endsWith('/messages'))
        expect(post?.[1]?.body).toBe(JSON.stringify({text: 'My own reply'}))
        expect(wrapper.find('[aria-label="Answer questions"]').exists()).toBe(true)
        wrapper.unmount()
        const reloaded = await mountSession(fetchMock)
        expect(reloaded.wrapper.find('[aria-label="Answer questions"]').exists()).toBe(true)
    })

    it("keeps disabled input and answer panel for transient unavailability", async () => {
        const view: TranscriptView = {...transcript, chat: {available: false, code: "busy", message: "Agent busy"}, entries: [{kind: "assistant", id: "question", timestamp: null, model: "m", html: "<p>Choose.</p>", text: "❓ **Q1** - **Deploy**: Choose.\na) Canary\n➡️ a: Safe"}]}
        const {wrapper} = await mountSession(vi.fn(async () => jsonResponse(200, view)))
        await wrapper.get('[aria-label="Write message"]').trigger("click")
        expect(wrapper.get('textarea').attributes("disabled")).toBeUndefined()
        expect(wrapper.find('[aria-label="Answer questions"]').exists()).toBe(true)
        expect(wrapper.get('[role="tooltip"]').text()).toBe("Agent busy")
    })

    it("keeps the open question and focused note when a transcript refresh merges new questions", async () => {
        localStorage.clear()
        const old = {kind: "assistant" as const, id: "old", timestamp: null, model: "m", html: "", text: "❓ **Q3** - **First**: Who?\n❓ **Q12** - **Current**: Who?"}
        let view: TranscriptView = {...transcript, chat: {available: true, code: "available", message: ""}, entries: [old]}
        const {wrapper} = await mountSession(vi.fn(async () => jsonResponse(200, view)))
        await wrapper.get('[aria-label="Next (Enter)"]').trigger("click")
        await wrapper.get('[aria-label="Optional note"]').trigger("click")
        const note = getByRole(wrapper.element, "textbox", {name: "Optional note"}) as HTMLInputElement
        note.focus()
        await wrapper.get('textarea.ui-input-auto-grow').setValue("keep focus")
        view = {...view, entries: [old, {...old, id: "new", text: "❓ **Q1** - **New**: Who?"}]}
        updateSettings({agentContext: "collapsed"})
        await flushPromises()
        expect(wrapper.get('[aria-label^="Show Q12 in conversation"]').attributes('aria-label')).toContain("earlier")
        expect(wrapper.text()).not.toContain("A newer message arrived")
        expect(document.activeElement).toBe(note)
        expect(note.value).toBe("keep focus")
        expect(queryByRole(wrapper.element, "textbox", {name: "Message agent"})).toBeNull()
    })

    it.each(['remove', 'send', 'unmount'] as const)('holds a build update for an attachment-only draft until %s', async action => {
        const {hasUnsentWork, updateReady} = await import('../reloadDrafts')
        const {DashboardSocket} = await import('../socket')
        const reload = vi.fn()
        vi.stubGlobal('location', {...location, reload})
        class Socket { static last: Socket; onclose?: (event: CloseEvent) => void; close() {} }
        class ConnectedSocket extends Socket { constructor() { super(); Socket.last = this } }
        vi.stubGlobal('WebSocket', ConnectedSocket)
        sessionStorage.clear()
        const dashboard = new Dashboard(() => ({start() {}, stop() {}, send() {}}))
        dashboard.state.connected = true
        dashboard.state.uploads = {enabled: true, max_file_mib: 25, max_files: 10, max_request_mib: 50}
        const view: TranscriptView = {...transcript, chat: {available: true, code: 'available', message: ''}}
        const {wrapper} = await mountSession(vi.fn(async (_input, init) => jsonResponse(200, init?.method === 'POST' ? {code: 'delivered', message: ''} : view)), dashboard)
        const input = wrapper.get('input[type=file]').element as HTMLInputElement
        Object.defineProperty(input, 'files', {value: [new File(['one'], 'one.txt')]})
        await wrapper.get('input[type=file]').trigger('change')
        await vi.waitFor(() => expect(wrapper.get('[aria-label="Send message"]').attributes('disabled')).toBeUndefined())
        const socket = new DashboardSocket({onMessage() {}, onUnauthorized() {}})
        socket.start()
        Socket.last.onclose?.({code: 4002} as CloseEvent)
        expect(reload).not.toHaveBeenCalled()
        expect(updateReady.value).toBe(true)
        expect(wrapper.text()).toContain('one.txt')
        if (action === 'remove') await wrapper.get('[aria-label="Remove one.txt"]').trigger('click')
        else if (action === 'send') { await wrapper.get('[aria-label="Send message"]').trigger('click'); await flushPromises() }
        else wrapper.unmount()
        expect(hasUnsentWork.value).toBe(false)
        expect(reload).toHaveBeenCalledTimes(1)
        socket.stop()
        sessionStorage.clear()
    })

    it('retains ordered attachments on failure and clears them after success', async () => {
        const dashboard = new Dashboard(() => ({start() {}, stop() {}, send() {}}))
        dashboard.state.connected = true
        dashboard.state.uploads = {enabled: true, max_file_mib: 25, max_files: 10, max_request_mib: 50}
        const view: TranscriptView = {...transcript, chat: {available: true, code: 'available', message: ''}}
        let failed = true
        const fetchMock = vi.fn<typeof fetch>(async (_input, init) => init?.method === 'POST' ? jsonResponse(failed ? 507 : 200, failed ? {detail: 'No <b>space</b>'} : {code: 'delivered', message: ''}) : jsonResponse(200, view))
        const {wrapper} = await mountSession(fetchMock, dashboard)
        const input = wrapper.get('input[type=file]').element as HTMLInputElement
        Object.defineProperty(input, 'files', {configurable: true, value: [new File(['one'], 'one.txt'), new File(['two'], 'two.txt')]})
        await wrapper.get('input[type=file]').trigger('change')
        await vi.waitFor(() => expect(wrapper.get('[aria-label="Send message"]').attributes('disabled')).toBeUndefined())
        await wrapper.get('[aria-label="Send message"]').trigger('click')
        await flushPromises()
        expect(wrapper.text()).toContain('one.txt')
        expect(wrapper.text()).toContain('two.txt')
        const send = wrapper.get('[aria-label^="Send message"]').element
        const description = document.getElementById(send.getAttribute('aria-describedby') ?? '')
        expect(description?.textContent).toBe('No <b>space</b>')
        // A FormData body lets the browser read the files from disk while it sends them.
        const post = fetchMock.mock.calls.find(([, init]) => init?.method === 'POST')![1]!
        expect(post.body).toBeInstanceOf(FormData)
        expect((post.body as FormData).getAll('files').map(file => (file as File).name)).toEqual(['one.txt', 'two.txt'])
        expect((post.headers as Headers).has('Content-Type')).toBe(false)
        failed = false
        await wrapper.get('[aria-label="Send message"]').trigger('click')
        await flushPromises()
        expect(wrapper.text()).not.toContain('one.txt')
        const posts = fetchMock.mock.calls.filter(([input, init]) => init?.method === 'POST' && String(input).endsWith('/messages'))
        expect(posts).toHaveLength(2)
    })

    it("sends captured answers without completing a newer question set", async () => {
        localStorage.clear()
        const old = {kind: "assistant" as const, id: "old", timestamp: null, model: "m", html: "", text: "❓ **Q1** - **First**: Who?"}
        let view: TranscriptView = {...transcript, chat: {available: true, code: "available", message: ""}, entries: [old]}
        let resolve!: (response: Response) => void
        const fetchMock = vi.fn<typeof fetch>(async (input, init) => init?.method === "POST" && String(input).endsWith("/messages") ? new Promise<Response>(r => { resolve = r }) : jsonResponse(200, view))
        updateSettings({readerSpeed: "off"})
        vi.spyOn(Element.prototype, "getBoundingClientRect").mockImplementation(function (this: Element) {
            return this.classList.contains("transcript") ? new DOMRect(0, 0, 400, 1800) : new DOMRect()
        })
        const scroll = vi.spyOn(window, "scrollTo").mockImplementation(() => {})
        const {wrapper} = await mountSession(fetchMock)
        await wrapper.get('textarea').setValue('First team')
        await wrapper.get('[aria-label="Send (Enter)"]').trigger('click')
        await wrapper.get('[aria-label="Press Enter again to send"]').trigger('click')
        view = {...view, entries: [old, {...old, id: 'new', text: '❓ **Q2** - **Next**: Who?'}]}
        updateSettings({agentContext: 'collapsed'})
        await flushPromises()
        scroll.mockClear()
        resolve(jsonResponse(200, {code: "delivered", message: ""}))
        await flushPromises()
        expect(wrapper.find('[aria-label="Show Q2 in conversation"]').exists()).toBe(true)
        expect(wrapper.find('[aria-label="Show Q1 in conversation"]').exists()).toBe(false)
        expect(scroll).toHaveBeenLastCalledWith(0, 1800 - window.innerHeight)
        await vi.waitFor(() => expect(document.activeElement).toBe(getByRole(wrapper.element, 'textbox', {name: 'Answer'})))
        expect(fetchMock.mock.calls.find(([input, init]) => init?.method === 'POST' && String(input).endsWith('/messages'))?.[1]?.body).toBe(JSON.stringify({text: 'Q1: First team'}))
        view = {...view, entries: [...view.entries, {kind: 'user', id: 'sent', timestamp: null, html: '', text: 'Q1: First team', meta: false, label: null, expandable: false}]}
        updateSettings({agentContext: 'hidden'})
        await flushPromises()
        expect(wrapper.find('[aria-label="Show Q2 in conversation"]').exists()).toBe(true)
        wrapper.unmount()
        const reloaded = await mountSession(fetchMock)
        expect(reloaded.wrapper.find('[aria-label="Show Q2 in conversation"]').exists()).toBe(true)
        reloaded.wrapper.unmount()
        const again = await mountSession(fetchMock)
        await again.wrapper.get('[aria-label="Write message"]').trigger('click')
        await again.wrapper.get('.composer-controls textarea').setValue('Ordinary message')
        await again.wrapper.get('[aria-label="Send message"]').trigger('click')
        resolve(jsonResponse(200, {code: 'delivered', message: ''}))
        await flushPromises()
        const posts = fetchMock.mock.calls.filter(([input, init]) => init?.method === 'POST' && String(input).endsWith('/messages'))
        expect(posts).toHaveLength(2)
        expect(posts[1][1]?.body).toBe(JSON.stringify({text: 'Ordinary message'}))
        expect(again.wrapper.find('[aria-label="Answer questions"]').exists()).toBe(true)
    })

    it('consumes an attachment answer echo once, including across reload', async () => {
        localStorage.clear()
        const dashboard = new Dashboard(() => ({start() {}, stop() {}, send() {}}))
        dashboard.state.connected = true
        dashboard.state.uploads = {enabled: true, max_file_mib: 25, max_files: 10, max_request_mib: 50}
        const old = {kind: 'assistant' as const, id: 'old', timestamp: null, model: 'm', html: '', text: '❓ **Q1** - **First**: Who?'}
        let view: TranscriptView = {...transcript, chat: {available: true, code: 'available', message: ''}, entries: [old]}
        const fetchMock = vi.fn<typeof fetch>(async (_input, init) => jsonResponse(200, init?.method === 'POST' ? {code: 'delivered', message: ''} : view))
        const {wrapper} = await mountSession(fetchMock, dashboard)
        await wrapper.get('textarea').setValue('Team')
        await wrapper.get('[aria-label="Write message"]').trigger('click')
        const input = wrapper.get('input[type=file]').element as HTMLInputElement
        Object.defineProperty(input, 'files', {configurable: true, value: [new File(['x'], 'note.txt')]})
        await wrapper.get('input[type=file]').trigger('change')
        await wrapper.get('[aria-label="Back to questions (1)"]').trigger('click')
        await vi.waitFor(() => expect(wrapper.get('[aria-label="Send (Enter)"]').attributes('disabled')).toBeUndefined())
        await wrapper.get('[aria-label="Send (Enter)"]').trigger('click')
        await wrapper.get('[aria-label="Press Enter again to send"]').trigger('click')
        await flushPromises()
        view = {...view, entries: [old, {...old, id: 'new', text: '❓ **Q2** - **Next**: Who?'}]}
        updateSettings({agentContext: 'collapsed'})
        await flushPromises()
        const echo = {kind: 'user' as const, id: 'echo', timestamp: null, html: '', text: 'Q1: Team\n\n[attachment: /tmp/jailbee-uploads/s-1/123-deadbeef-note.txt]', meta: false, label: null, expandable: false}
        view = {...view, entries: [...view.entries, echo]}
        updateSettings({agentContext: 'hidden'})
        await flushPromises()
        expect(wrapper.find('[aria-label="Show Q2 in conversation"]').exists()).toBe(true)
        wrapper.unmount()
        const reload = await mountSession(fetchMock, dashboard)
        expect(reload.wrapper.find('[aria-label="Show Q2 in conversation"]').exists()).toBe(true)
        view = {...view, entries: [...view.entries, {...echo, id: 'plain', text: 'Q1: Team'}]}
        updateSettings({agentContext: 'collapsed'})
        await flushPromises()
        expect(reload.wrapper.find('[aria-label="Answer questions"]').exists()).toBe(true)
    })

    it('shows a failed direct answer send and retries the same answers without a status line', async () => {
        localStorage.clear()
        const view: TranscriptView = {...transcript, chat: {available: true, code: 'available', message: ''}, entries: [{kind: 'assistant', id: 'question', timestamp: null, model: 'm', html: '', text: '❓ **Q1** - **Choose**: Pick.\na) Alpha\nb) Beta\n➡️ a: Safe'}]}
        let fail = true
        const fetchMock = vi.fn<typeof fetch>(async (input, init) => jsonResponse(200, init?.method === 'POST' && String(input).endsWith('/messages') ? {code: fail ? 'busy' : 'delivered', message: fail ? 'Agent terminal is busy' : ''} : view))
        const {wrapper} = await mountSession(fetchMock)
        await wrapper.get('input[value="b"]').setValue()
        await wrapper.get('[aria-label="Send (Enter)"]').trigger('click')
        await wrapper.get('[aria-label="Press Enter again to send"]').trigger('click')
        await flushPromises()
        const send = getByRole(wrapper.element, 'button', {name: 'Send (Enter)'})
        const description = document.getElementById(send.getAttribute('aria-describedby') ?? '')
        expect(description?.textContent).toBe('Agent terminal is busy')
        expect(queryByRole(wrapper.element, 'status')).toBeNull()
        expect((wrapper.get('input[value="b"]').element as HTMLInputElement).checked).toBe(true)
        fail = false
        await wrapper.get('[aria-label="Send (Enter)"]').trigger('click')
        await wrapper.get('[aria-label="Press Enter again to send"]').trigger('click')
        await flushPromises()
        const posts = fetchMock.mock.calls.filter(([input, init]) => init?.method === 'POST' && String(input).endsWith('/messages'))
        expect(posts.map(([, init]) => init?.body)).toEqual([JSON.stringify({text: 'Q1: b'}), JSON.stringify({text: 'Q1: b'})])
        expect(wrapper.find('[aria-label="Answer questions"]').exists()).toBe(false)
        expect(getByRole(wrapper.element, 'tooltip').textContent).toBe('Waiting for transcript')
    })

    it.each(['dialog', 'outside'])('preserves %s focus when an answer delivery resolves', async guard => {
        localStorage.clear()
        const view: TranscriptView = {...transcript, chat: {available: true, code: 'available', message: ''}, entries: [{kind: 'assistant', id: 'question', timestamp: null, model: 'm', html: '', text: '❓ **Q1** - **Choose**: Pick.\na) Alpha\n➡️ a: Safe'}]}
        let resolve!: (response: Response) => void
        const fetchMock = vi.fn<typeof fetch>(async (input, init) => init?.method === 'POST' && String(input).endsWith('/messages') ? new Promise<Response>(r => { resolve = r }) : jsonResponse(200, view))
        const {wrapper} = await mountSession(fetchMock)
        await wrapper.get('[aria-label="Send (Enter)"]').trigger('click')
        await wrapper.get('[aria-label="Press Enter again to send"]').trigger('click')
        const outside = document.createElement('button')
        if (guard === 'dialog') outside.setAttribute('role', 'dialog')
        document.body.append(outside)
        outside.focus()
        try {
            resolve(jsonResponse(200, {code: 'delivered', message: ''}))
            await flushPromises()
            expect(wrapper.find('[aria-label="Answer questions"]').exists()).toBe(false)
            expect(document.activeElement).toBe(outside)
        } finally { outside.remove() }
    })

    it('restores included answers after an excluded free message is delivered', async () => {
        localStorage.clear()
        const view: TranscriptView = {...transcript, chat: {available: true, code: 'available', message: ''}, entries: [{kind: 'assistant', id: 'question', timestamp: null, model: 'm', html: '', text: '❓ **Q1** - **Choose**: Pick.\na) Alpha\n➡️ a: Safe'}]}
        const fetchMock = vi.fn<typeof fetch>(async (input, init) => jsonResponse(200, init?.method === 'POST' && String(input).endsWith('/messages') ? {code: 'delivered', message: ''} : view))
        const {wrapper} = await mountSession(fetchMock)
        await wrapper.get('[aria-label="Write message"]').trigger('click')
        await wrapper.get('[aria-label="Back to questions (1)"]').trigger('click')
        await wrapper.get('input[value="a"]').trigger('click')
        await wrapper.get('[aria-label="Write message"]').trigger('click')
        await wrapper.get('.composer-controls textarea').setValue('Why?')
        await wrapper.get('[aria-label="Remove answers from message"]').trigger('click')
        await wrapper.get('[aria-label="Send message"]').trigger('click')
        await flushPromises()
        await wrapper.get('.composer-controls textarea').setValue('Next message')
        expect(wrapper.text()).toContain('+ answers to 1 question')
    })

    it('restores inclusion for edited answers retained after delivery', async () => {
        localStorage.clear()
        const view: TranscriptView = {...transcript, chat: {available: true, code: 'available', message: ''}, entries: [{kind: 'assistant', id: 'question', timestamp: null, model: 'm', html: '', text: '❓ **Q1** - **Choose**: Pick.\na) Alpha\nb) Beta\n➡️ a: Safe'}]}
        let resolve!: (response: Response) => void
        const fetchMock = vi.fn<typeof fetch>(async (input, init) => init?.method === 'POST' && String(input).endsWith('/messages') ? new Promise<Response>(r => { resolve = r }) : jsonResponse(200, view))
        const {wrapper} = await mountSession(fetchMock)
        await wrapper.get('[aria-label="Send (Enter)"]').trigger('click')
        await wrapper.get('[aria-label="Press Enter again to send"]').trigger('click')
        // Another device can edit a shared answer while this POST is pending.
        const composer = wrapper.findComponent({name: 'AgentComposer'})
        composer.vm.$emit('update:answers', [{value: 'b', note: ''}])
        await flushPromises()
        await wrapper.get('[aria-label="Write message"]').trigger('click')
        await wrapper.get('[aria-label="Remove answers from message"]').trigger('click')
        resolve(jsonResponse(200, {code: 'delivered', message: ''}))
        await flushPromises()
        expect(wrapper.text()).toContain('+ answers to 1 question')
    })

    it('sends the currently selected answer', async () => {
        localStorage.clear()
        const view: TranscriptView = {...transcript, chat: {available: true, code: 'available', message: ''}, entries: [{kind: 'assistant', id: 'question', timestamp: null, model: 'm', html: '', text: '❓ **Q1** - **Choose**: Pick.\na) Alpha\nb) Beta\n➡️ a: Safe'}]}
        const fetchMock = vi.fn<typeof fetch>(async (_input, init) => jsonResponse(200, init?.method === 'POST' ? {code: 'delivered', message: ''} : view))
        const {wrapper} = await mountSession(fetchMock)
        await wrapper.get('input[value="b"]').setValue()
        await wrapper.get('[aria-label="Send (Enter)"]').trigger('click')
        await wrapper.get('[aria-label="Press Enter again to send"]').trigger('click')
        await flushPromises()
        expect(fetchMock.mock.calls.filter(([input, init]) => init?.method === 'POST' && String(input).endsWith('/messages'))[0][1]?.body).toBe(JSON.stringify({text: 'Q1: b'}))
        expect(wrapper.find('[aria-label="Answer questions"]').exists()).toBe(false)
    })

    it.each(["reconnect", "context reload", "new questions"])("dismisses delivered answers even after %s during the POST", async reset => {
        localStorage.clear()
        const dashboard = new Dashboard(() => ({start() {}, stop() {}, send() {}}))
        dashboard.state.connected = true
        let resolve!: (response: Response) => void
        const view: TranscriptView = {...transcript, chat: {available: true, code: "available", message: ""}, entries: [{
            kind: "assistant", id: "question", message_id: "message", timestamp: null, model: "m", html: "", text: "❓ **Q1** - **Deploy**: Choose.\na) Canary\n➡️ a: Safe",
        }]}
        const fetchMock = vi.fn<typeof fetch>(async (input, init) => {
            if (init?.method === "POST" && String(input).endsWith("/messages")) return new Promise<Response>(r => { resolve = r })
            return jsonResponse(200, String(input).endsWith("/summary") ? {} : view)
        })
        const {wrapper} = await mountSession(fetchMock, dashboard)
        if (reset === "new questions") {
            await wrapper.get('[aria-label="Optional note"]').trigger("click")
            await wrapper.get('textarea.ui-input-auto-grow').setValue("sent note")
        }
        await wrapper.get('[aria-label="Send (Enter)"]').trigger("click")
        await wrapper.get('[aria-label="Press Enter again to send"]').trigger("click")
        if (reset === "reconnect") dashboard.state.connected = false
        else {
            if (reset === "new questions") view.entries.push({kind: "assistant", id: "new-question", message_id: "new-message", timestamp: null, model: "m", html: "", text: "❓ **Q2** - **New owner**: Who?"})
            updateSettings({agentContext: "collapsed"})
        }
        await flushPromises()
        if (reset !== "new questions") expect(wrapper.get('button[aria-label="Send answers: Sending…"]').attributes("disabled")).toBeDefined()
        resolve(jsonResponse(200, {code: "delivered", message: ""}))
        await flushPromises()
        if (reset === "new questions") {
            expect(wrapper.find('[aria-label="Answer questions"]').exists()).toBe(true)
            expect(wrapper.get('[aria-label="Show Q2 in conversation"]').text()).toContain("Q2")
            expect(wrapper.get('[aria-label="Show Q2 in conversation"]').attributes('title')).toContain("New owner")
        } else expect(wrapper.find('[aria-label="Answer questions"]').exists()).toBe(false)
        expect(fetchMock.mock.calls.filter(([input, init]) => init?.method === "POST" && String(input).endsWith("/messages"))).toHaveLength(1)
        if (reset === "new questions") {
            await vi.waitFor(() => expect(document.activeElement).toBe(getByRole(wrapper.element, 'textbox', {name: 'Answer'})))
        } else expect(document.activeElement).toBe(getByRole(wrapper.element, "textbox", {name: "Message agent"}))
    })

    it("does not fetch an invalid summary when leaving the session route", async () => {
        const fetchMock = vi.fn<typeof fetch>(async input => jsonResponse(200,
            String(input).endsWith("/summary") ? {} : transcript,
        ))
        const {router} = await mountSession(fetchMock)
        fetchMock.mockClear()
        await router.push("/repos/alpha")
        await flushPromises()
        expect(fetchMock.mock.calls.filter(([input]) => String(input).endsWith("/summary"))).toEqual([])
    })

    it.each(["alpha-1", null])("keeps the root, repo and container breadcrumb (%s)", async container => {
        const {wrapper} = await mountSession(vi.fn(async input => jsonResponse(200,
            String(input).endsWith('/summary') ? {container} : transcript,
        )))
        const links = wrapper.findAll('nav[aria-label="Breadcrumb"] a')
        expect(wrapper.get('nav button[aria-label="JailBee"]').attributes('aria-haspopup')).toBe('dialog')
        expect(links.map(link => link.text())).toEqual(["alpha", ...(container ? [container] : [])])
        if (container) expect(links.at(-1)!.attributes('href')).toBe('/containers/alpha-1')
        else expect(wrapper.find('.crumb-placeholder').exists()).toBe(false)
    })


    it("opens jump from the reader shortcut, but not while typing", async () => {
        updateSettings({displayProfile: "eink"})
        const {wrapper} = await mountSession(vi.fn().mockResolvedValue(jsonResponse(200, transcript)), new Dashboard(() => ({start() {}, stop() {}, send() {}})))
        const input = document.createElement("input")
        document.body.append(input)
        input.dispatchEvent(new KeyboardEvent("keydown", {key: "j", bubbles: true}))
        await wrapper.vm.$nextTick()
        expect(queryByRole(document.body, "button", {name: "Latest answer"})).toBeNull()
        window.dispatchEvent(new KeyboardEvent('keydown', {key: 'j'}))
        await flushPromises()
        expect(getByRole(document.body, "dialog", {name: "Quick settings"})).toBeTruthy()
        document.activeElement?.dispatchEvent(new KeyboardEvent("keydown", {key: "Escape", bubbles: true}))
        await flushPromises()
        document.activeElement?.dispatchEvent(new KeyboardEvent("keydown", {key: "Escape", bubbles: true}))
        await flushPromises()
        // The e-ink page indicator left the title bar; the reading view has no separate page counter.
        expect(wrapper.find('.page-indicator').exists()).toBe(false)
        input.remove()
    })

    it("opens the shortcut reference with ? and restores focus on close", async () => {
        const {wrapper} = await mountSession(vi.fn().mockResolvedValue(jsonResponse(200, transcript)))
        const origin = wrapper.get('[aria-label="Quick settings"]').element as HTMLElement
        origin.focus()
        origin.dispatchEvent(new KeyboardEvent("keydown", {key: "?", shiftKey: true, bubbles: true}))
        await flushPromises()
        const dialog = getByRole(document.body, "dialog", {name: "Keyboard shortcuts"})
        const keys = Array.from(dialog.querySelectorAll('dt'), element => element.textContent)
        const descriptions = Array.from(dialog.querySelectorAll('dd'), element => element.textContent)
        expect(keys).toEqual(readerShortcuts.map(shortcut => shortcut.key))
        expect(descriptions).toEqual(readerShortcuts.map(shortcut => shortcut.description))
        expect(dialog.textContent).toContain("Esc, then Shift+Enter to go back")
        getByRole(dialog, "button", {name: "Close dialog"}).click()
        await flushPromises()
        expect(document.activeElement).toBe(origin)
    })

    it("opens hidden answers and message by keyboard and ignores typing and modified keys", async () => {
        localStorage.setItem("jailbee.composerExpanded", "0")
        const view: TranscriptView = {...transcript, chat: {available: true, code: "available", message: ""}, entries: [{kind: "assistant", id: "q", timestamp: null, model: "m", html: "", text: "❓ **Q1** - **Deploy**: Choose.\na) Canary\nb) Stable"}]}
        const {wrapper} = await mountSession(vi.fn().mockResolvedValue(jsonResponse(200, view)))
        window.dispatchEvent(new KeyboardEvent("keydown", {key: ".", ctrlKey: true}))
        await flushPromises()
        expect(queryByRole(wrapper.element, "button", {name: "Show Q1 in conversation"})).toBeNull()
        window.dispatchEvent(new KeyboardEvent("keydown", {key: "."}))
        await flushPromises()
        expect(getByRole(wrapper.element, "button", {name: "Show Q1 in conversation"})).toBeTruthy()
        const radio = wrapper.get('input[type="radio"]').element as HTMLInputElement
        expect(document.activeElement).toBe(radio)
        radio.dispatchEvent(new KeyboardEvent("keydown", {key: "/", shiftKey: true, bubbles: true}))
        await flushPromises()
        const field = getByRole(wrapper.element, "textbox", {name: "Message agent"})
        expect(document.activeElement).toBe(field)
        field.dispatchEvent(new KeyboardEvent("keydown", {key: "?", bubbles: true}))
        await flushPromises()
        expect(queryByRole(document.body, "dialog", {name: "Keyboard shortcuts"})).toBeNull()
    })

    it("ignores handled and composing shortcuts even with pending questions", async () => {
        const view: TranscriptView = {...transcript, chat: {available: true, code: "available", message: ""}, entries: [{kind: "assistant", id: "q", timestamp: null, model: "m", html: "", text: "❓ **Q1** - **Deploy**: Choose.\na) Canary"}]}
        const {wrapper} = await mountSession(vi.fn().mockResolvedValue(jsonResponse(200, view)))
        for (const key of ["?", "."]) {
            const handled = new KeyboardEvent("keydown", {key, cancelable: true})
            handled.preventDefault()
            window.dispatchEvent(handled)
            window.dispatchEvent(new KeyboardEvent("keydown", {key, isComposing: true}))
        }
        await flushPromises()
        expect(queryByRole(document.body, "dialog", {name: "Keyboard shortcuts"})).toBeNull()
        expect(getByRole(wrapper.element, "button", {name: "Show Q1 in conversation"})).toBeTruthy()
    })

    it.each(["missing questions", "disabled", "unavailable", "subagent"])("does not consume composer shortcuts without an enabled target (%s)", async state => {
        const chat = state === "missing questions" ? {available: true, code: "available", message: ""}
            : state === "disabled" ? {available: false, code: "permission_denied", message: "Disabled"}
            : {available: false, code: "busy", message: "Busy"}
        const entries: TranscriptView['entries'] = state === "missing questions" ? transcript.entries : [{kind: "assistant", id: "q", timestamp: null, model: "m", html: "", text: "❓ **Q1** - **Deploy**: Choose.\na) Canary"}]
        const {wrapper, router} = await mountSession(vi.fn(async () => jsonResponse(200, {...transcript, chat, entries})))
        if (state === "subagent") {
            await router.push("/repos/alpha/sessions/claude/s-1/subagents/child")
            await flushPromises()
        }
        // The message field stays editable while chat is unavailable, so only a
        // subagent (no composer) leaves "/" unconsumed; see the next test.
        for (const key of state === "subagent" ? ["/", "."] : ["."]) {
            const event = new KeyboardEvent("keydown", {key, cancelable: true})
            window.dispatchEvent(event)
            await flushPromises()
            expect(event.defaultPrevented).toBe(false)
        }
        if (state !== "unavailable") expect(queryByRole(wrapper.element, "button", {name: "Show Q1 in conversation"})).toBeNull()
    })

    it.each(["disabled", "unavailable"])("focuses the always-editable message field with / while chat is %s", async state => {
        const chat = state === "disabled" ? {available: false, code: "permission_denied", message: "Disabled"} : {available: false, code: "busy", message: "Busy"}
        const {wrapper} = await mountSession(vi.fn(async () => jsonResponse(200, {...transcript, chat})))
        const event = new KeyboardEvent("keydown", {key: "/", cancelable: true})
        window.dispatchEvent(event)
        await flushPromises()
        expect(event.defaultPrevented).toBe(true)
        expect(document.activeElement).toBe(getByRole(wrapper.element, "textbox", {name: "Message agent"}))
    })

    it.each(["/", ".", "?", "j"])("runs %s with focus on an answer radio", async key => {
        const view: TranscriptView = {...transcript, chat: {available: true, code: "available", message: ""}, entries: [{kind: "assistant", id: "q", timestamp: null, model: "m", html: "", text: "❓ **Q1** - **Deploy**: Choose.\na) Canary"}]}
        const {wrapper} = await mountSession(vi.fn(async () => jsonResponse(200, view)))
        window.dispatchEvent(new KeyboardEvent("keydown", {key: "."}))
        await flushPromises()
        const radio = wrapper.get('input[type="radio"]').element as HTMLInputElement
        expect(document.activeElement).toBe(radio)
        const event = new KeyboardEvent("keydown", {key, bubbles: true, cancelable: true})
        radio.dispatchEvent(event)
        await flushPromises()
        expect(event.defaultPrevented).toBe(true)
        if (key === "/") expect(document.activeElement).toBe(getByRole(wrapper.element, "textbox", {name: "Message agent"}))
        else if (key === ".") expect(document.activeElement).toBe(radio)
        else if (key === "?") expect(getByRole(document.body, "dialog", {name: "Keyboard shortcuts"})).toBeTruthy()
        else expect(getByRole(document.body, "button", {name: "Latest answer"})).toBeTruthy()
    })

    it("opens shortcut help from the logo menu", async () => {
        const {wrapper} = await mountSession(vi.fn().mockResolvedValue(jsonResponse(200, transcript)), new Dashboard(() => ({start() {}, stop() {}, send() {}})))
        await wrapper.get('button[aria-label="JailBee"]').trigger("click")
        await flushPromises()
        getByRole(document.body, "button", {name: "Keyboard shortcuts"}).click()
        await flushPromises()
        expect(getByRole(document.body, "dialog", {name: "Keyboard shortcuts"})).toBeTruthy()
    })

    it("does not open jump over the quick settings dialog", async () => {
        const {wrapper} = await mountSession(vi.fn().mockResolvedValue(jsonResponse(200, transcript)))
        await wrapper.get('[aria-label="Quick settings"]').trigger("click")
        expect(document.body.querySelectorAll('[role="dialog"]')).toHaveLength(1)
        document.activeElement?.dispatchEvent(new KeyboardEvent("keydown", {key: "j", bubbles: true}))
        await wrapper.vm.$nextTick()
        expect(queryByRole(document.body, "button", {name: "Latest answer"})).toBeNull()
        expect(document.body.querySelectorAll('[role="dialog"]')).toHaveLength(1)
    })

    it.each(['reduced motion', 'eink'] as const)('jumps immediately with %s enabled before the jump', async mode => {
        updateSettings({displayProfile: mode === 'eink' ? 'eink' : 'normal', readerSpeed: 'fast'})
        vi.stubGlobal('matchMedia', () => ({matches: mode === 'reduced motion', addEventListener() {}, removeEventListener() {}}))
        vi.spyOn(document.documentElement, 'scrollHeight', 'get').mockReturnValue(5000)
        vi.spyOn(window, 'scrollY', 'get').mockReturnValue(0)
        const scroll = vi.spyOn(window, 'scrollTo').mockImplementation(() => {})
        vi.spyOn(Element.prototype, 'getBoundingClientRect').mockImplementation(function (this: Element) {
            if (this.id === 'entry-u1') return new DOMRect(0, 100.4, 400, 60)
            if (this.classList.contains('transcript')) return new DOMRect(0, 0, 400, 4000)
            return new DOMRect()
        })
        const {wrapper} = await mountSession(vi.fn().mockResolvedValue(jsonResponse(200, transcript)))
        const frames = new Map<number, FrameRequestCallback>()
        let nextFrame = 0
        vi.stubGlobal('requestAnimationFrame', (callback: FrameRequestCallback) => { frames.set(++nextFrame, callback); return nextFrame })
        vi.stubGlobal('cancelAnimationFrame', (id: number) => frames.delete(id))
        scroll.mockClear()
        window.dispatchEvent(new KeyboardEvent('keydown', {key: 'j'}))
        await wrapper.vm.$nextTick()
        await flushPromises()
        getByRole(getByRole(document.body, 'dialog', {name: 'Quick settings'}), 'button', {name: 'Fix it'}).click()
        await flushPromises()
        const destination = mode === 'eink' ? 100 : 100.4
        expect(scroll.mock.calls).toEqual([[0, destination]])
        for (let i = 0; i < 20 && frames.size; i++) {
            const pending = [...frames.values()]
            frames.clear()
            pending.forEach(frame => frame(performance.now() + 1000 + i * 16))
        }
        expect(frames.size).toBe(0)
        expect(scroll.mock.calls).toEqual([[0, destination]])
    })

    it("jumps to a selected prompt and latest answer", async () => {
        updateSettings({readerSpeed: "off"})
        let y = 0
        vi.spyOn(window, "scrollY", "get").mockImplementation(() => y)
        vi.spyOn(window, "scrollTo").mockImplementation((_x, top) => { if (top !== undefined) y = top })
        vi.spyOn(Element.prototype, "getBoundingClientRect").mockImplementation(function (this: Element) {
            if (this.id === "entry-u1") return new DOMRect(0, 100 - y, 400, 60)
            if (this.id === "entry-a2") return new DOMRect(0, 900 - y, 400, 80)
            return new DOMRect()
        })
        const {wrapper} = await mountSession(vi.fn().mockResolvedValue(jsonResponse(200, transcript)))
        window.dispatchEvent(new KeyboardEvent("keydown", {key: "j"}))
        await wrapper.vm.$nextTick()
        await flushPromises()
        getByRole(getByRole(document.body, "dialog", {name: "Quick settings"}), "button", {name: "Fix it"}).click()
        await flushPromises()
        expect(window.scrollY).toBe(100)
        window.dispatchEvent(new KeyboardEvent("keydown", {key: "j"}))
        await wrapper.vm.$nextTick()
        await flushPromises()
        getByRole(getByRole(document.body, "dialog", {name: "Quick settings"}), "button", {name: "Latest answer"}).click()
        await flushPromises()
        expect(window.scrollY).toBe(900)
    })

    it("opens a jump panel listing only user prompts in order", async () => {
        const view = {...transcript, entries: [...transcript.entries, {kind: "user" as const, id: "u3", timestamp: null, html: "<p>Next question</p>", meta: false, label: null, expandable: false}]}
        const {wrapper} = await mountSession(vi.fn().mockResolvedValue(jsonResponse(200, view)))
        window.dispatchEvent(new KeyboardEvent("keydown", {key: "j"}))
        await wrapper.vm.$nextTick()
        await flushPromises()
        const panel = getByRole(document.body, "dialog", {name: "Quick settings"})
        const promptRows = Array.from(panel.querySelectorAll('.prompt-row'), row => row.textContent)
        expect(promptRows).toEqual(['Fix it', 'Next question'])
        expect(panel.textContent).not.toContain('Plan')
        expect(panel.textContent).not.toContain('Done.')
    })
    it("fetches the session and renders prompts and answers with their models", async () => {
        const fetchMock = vi.fn().mockResolvedValue(jsonResponse(200, transcript))
        const {wrapper} = await mountSession(fetchMock)

        expect(fetchMock.mock.calls[0][0]).toBe("/api/repos/alpha/sessions/claude/s-1?meta=hidden")
        expect(wrapper.get("h1").text()).toBe("Fix the login bug")
        expect(wrapper.get("h1").attributes("title")).toContain("Session ID: s-1")
        const answers = wrapper.findAll(".entry.assistant")
        expect(answers).toHaveLength(2)
        expect(answers[0].html()).toContain("<h2>Plan</h2>")
        expect(answers[0].get(".model").text()).toBe("claude-opus-5-5")
        expect(answers[1].get(".model").text()).toBe("claude-sonnet-5")
        expect(wrapper.get(".entry.user").html()).toContain("<p>Fix it</p>")
    })

    it("folds each tool call with its result attached, not as a separate entry", async () => {
        const {wrapper} = await mountSession(vi.fn().mockResolvedValue(jsonResponse(200, transcript)))
        expect(wrapper.findAll(".tool-call")).toHaveLength(1)
        expect(wrapper.text()).not.toContain("ok")
        await wrapper.get("button.tool-summary").trigger("click")
        expect(wrapper.get(".tool-result").text()).toContain("ok")
    })

    it("reveals the matching shell call by provider ID and leaves missing calls alone", async () => {
        updateSettings({readerSpeed: 'off'})
        const scroll = vi.spyOn(window, 'scrollTo').mockImplementation(() => {})
        const {wrapper} = await mountSession(vi.fn().mockResolvedValue(jsonResponse(200, {
            ...transcript, entries: [...transcript.entries, {
                kind: 'tool_call', id: 'other-entry', call_id: 'other-call', timestamp: null,
                name: 'Bash', summary: 'Bash: pytest', model: 'm',
            }],
        })))
        const call = wrapper.get('#entry-c1 button.tool-summary')
        const other = wrapper.get('#entry-other-entry button.tool-summary')
        const scrollsBefore = scroll.mock.calls.length
        expect(typeof wrapper.vm.revealToolCall).toBe('function')
        expect(await wrapper.vm.revealToolCall('c1')).toBe(false)
        expect(scroll.mock.calls).toHaveLength(scrollsBefore)
        expect(call.attributes('aria-expanded')).toBe('false')
        vi.spyOn(wrapper.get('#entry-c1').element, 'getBoundingClientRect').mockReturnValue({top: 350} as DOMRect)
        expect(await wrapper.vm.revealToolCall('toolu_1')).toBe(true)
        expect(call.attributes('aria-expanded')).toBe('true')
        expect(other.attributes('aria-expanded')).toBe('false')
        expect(wrapper.get('#entry-c1 .tool-result').text()).toBe('ok')
        expect(scroll).toHaveBeenLastCalledWith(0, 350)
    })

    it("keeps following the transcript when a known tool call has no jump target", async () => {
        updateSettings({readerSpeed: "off"})
        const scroll = vi.spyOn(window, "scrollTo").mockImplementation(() => {})
        const {wrapper} = await mountSession(vi.fn().mockResolvedValue(jsonResponse(200, transcript)))
        getByRole(wrapper.element, "button", {name: "Jump to end"})
        wrapper.get("#entry-c1").element.removeAttribute("id")
        scroll.mockClear()

        expect(await wrapper.vm.revealToolCall("toolu_1")).toBe(false)
        await flushPromises()
        expect(getByRole(wrapper.element, "button", {name: "Jump to end"})).toBeTruthy()
        expect(scroll).not.toHaveBeenCalled()
        expect(wrapper.get("button.tool-summary").attributes("aria-expanded")).toBe("false")
    })

    it("renders an unattached tool result as document content inside its entry", async () => {
        const result = {kind: "tool_result" as const, id: "orphan", timestamp: null, call_id: "missing",
            html: "<p>Unattached output</p>", truncated: false, full_length: 17, is_error: false}
        const {wrapper} = await mountSession(vi.fn().mockResolvedValue(jsonResponse(200, {
            ...transcript, entries: [...transcript.entries, result],
        })))
        expect(wrapper.get("#entry-orphan .prose").text()).toBe("Unattached output")
    })

    it("shows an agent's wrapper prompt as a muted meta block", async () => {
        const {wrapper} = await mountSession(vi.fn().mockResolvedValue(jsonResponse(200, transcript)))
        expect(wrapper.find(".entry.user.meta").exists()).toBe(true)
    })

    it("hides thinking until the device setting turns it on", async () => {
        reloadSettings()
        const {wrapper} = await mountSession(vi.fn().mockResolvedValue(jsonResponse(200, transcript)))
        expect(wrapper.find(".entry.thinking").exists()).toBe(false)

        updateSettings({showThinking: true})
        await wrapper.vm.$nextTick()
        expect(wrapper.get(".entry.thinking").text()).toContain("Thinking")
        updateSettings({showThinking: false})
    })

    it("folds and resets transcript details without hiding prose or changing the thinking preference", async () => {
        updateSettings({showThinking: true})
        vi.spyOn(window, 'scrollTo').mockImplementation(() => {})
        try {
            const {wrapper} = await mountSession(vi.fn<typeof fetch>(async input =>
                jsonResponse(200, String(input).includes('/entries/') ? {html: '<p>Detail</p>'} : transcript)))
            const thought = wrapper.get('.entry.thinking button')
            const shell = wrapper.get('#entry-c1 button.tool-summary')
            expect(thought.attributes('aria-expanded')).toBe('true')
            await shell.trigger('click')
            updateSettings({compactTranscript: true})
            await flushPromises()
            expect(thought.attributes('aria-expanded')).toBe('false')
            expect(shell.attributes('aria-expanded')).toBe('false')
            expect(wrapper.get('#entry-a1').text()).toContain('Plan')
            expect(await wrapper.vm.revealToolCall('toolu_1')).toBe(true)
            expect(shell.attributes('aria-expanded')).toBe('true')
            expect(thought.attributes('aria-expanded')).toBe('false')
            await thought.trigger('click')
            expect(thought.attributes('aria-expanded')).toBe('true')
            await thought.trigger('click')
            updateSettings({compactTranscript: false})
            await flushPromises()
            expect(thought.attributes('aria-expanded')).toBe('true')
            expect(shell.attributes('aria-expanded')).toBe('false')
        } finally {
            updateSettings({compactTranscript: false, showThinking: false})
        }
    })

    it("retries a thinking block whose text could not be loaded", async () => {
        reloadSettings()
        updateSettings({showThinking: true})
        let attempts = 0
        const fetchMock = vi.fn<typeof fetch>(async input => {
            if (String(input).includes("/entries/t1")) {
                attempts++
                return attempts === 1 ? jsonResponse(500, {error: "boom"}) : jsonResponse(200, {html: "<p>Deep thought</p>"})
            }
            return jsonResponse(200, transcript)
        })
        const {wrapper} = await mountSession(fetchMock)
        await flushPromises()
        expect(wrapper.get(".entry.thinking").text()).toContain("The thinking could not be loaded.")
        await wrapper.get(".entry.thinking button.retry-thinking").trigger("click")
        await flushPromises()
        expect(wrapper.get(".entry.thinking").text()).toContain("Deep thought")
        updateSettings({showThinking: false})
    })

    it('anchors the visible entry rather than its date divider when prepending', async () => {
        const scroll = vi.spyOn(window, 'scrollTo').mockImplementation(() => {})
        const user = (id: string, timestamp: string) => ({kind: 'user' as const, id, timestamp, html: '<p>Message</p>', meta: false, label: null, expandable: false})
        const fetchMock = vi.fn<typeof fetch>(async input => jsonResponse(200, {...transcript, start: String(input).includes('before=') ? 0 : 1, entries: String(input).includes('before=') ? [user('older', '2026-12-09T12:00:00')] : [user('current', '2026-12-10T12:00:00')]}))
        vi.spyOn(Element.prototype, 'getBoundingClientRect').mockImplementation(function (this: Element) {
            const prepended = !!document.querySelector('#entry-older')
            if (this.id === 'entry-current') return {top: prepended ? 300 : 100, bottom: prepended ? 350 : 150} as DOMRect
            if (this.classList.contains('date-divider')) return {top: 50, bottom: 80} as DOMRect
            return {top: 0, bottom: 0, height: 0} as DOMRect
        })
        const {wrapper} = await mountSession(fetchMock)
        scroll.mockClear()
        await wrapper.get('button.load-older').trigger('click')
        await flushPromises()
        expect(wrapper.find('#entry-older').exists()).toBe(true)
        expect(scroll).toHaveBeenCalledWith(0, 200)
    })

    it("stops paging back for the latest answer after a bounded number of pages", async () => {
        vi.spyOn(window, "scrollTo").mockImplementation(() => {})
        const tool = (id: string) => ({kind: "user" as const, id, timestamp: null, html: "<p>x</p>", meta: false, label: null, expandable: false})
        const pageStart = (url: string) => Number(new URL(url, "http://x").searchParams.get("before")) - 10
        let older = 0
        const fetchMock = vi.fn<typeof fetch>(async input => {
            const url = String(input)
            if (url.includes("before=")) {
                older++
                const start = pageStart(url)
                return jsonResponse(200, {...transcript, start, entries: [tool(`o${start}`)]})
            }
            return jsonResponse(200, {...transcript, start: 500, entries: [tool("only")]})
        })
        const {wrapper} = await mountSession(fetchMock)
        window.dispatchEvent(new KeyboardEvent("keydown", {key: "j"}))
        await wrapper.vm.$nextTick()
        await flushPromises()
        getByRole(getByRole(document.body, "dialog", {name: "Quick settings"}), "button", {name: "Latest answer"}).click()
        await flushPromises()
        expect(older).toBeGreaterThan(0)
        expect(older).toBeLessThanOrEqual(5)
    })

    it.each([
        ['normal', 1200, 624, 5000, false], ['eink', 1200, 624, 5000, false],
        ['normal', 2000, 1000, 5000, false], ['eink', 2000, 1000, 5000, false],
        ['normal', 1200, 624, 1250, true], ['eink', 1200, 624, 1250, true],
    ] as const)("places a %s question ending at %ipx at the same readable destination", async (displayProfile, bottom, destination, documentHeight, needsSpace) => {
        updateSettings({displayProfile})
        vi.spyOn(document.documentElement, 'scrollHeight', 'get').mockImplementation(() =>
            document.querySelector('.answer-jump-space') ? 5000 : documentHeight)
        const scroll = vi.spyOn(window, 'scrollTo').mockImplementation(() => {})
        vi.spyOn(Element.prototype, 'getBoundingClientRect').mockImplementation(function (this: Element) {
            if (this.closest('.prose')) return {top: 1000, bottom, height: bottom - 1000} as DOMRect
            if (this.classList.contains('agent-composer')) return {top: 600, bottom: 800, height: 200} as DOMRect
            if (this.classList.contains('transcript')) return {top: 0, bottom: 4000} as DOMRect
            return {top: 0, bottom: 0, height: 0} as DOMRect
        })
        const view: TranscriptView = {...transcript, chat: {available: true, code: 'available', message: ''}, entries: [{kind: 'assistant', id: 'question', timestamp: null, model: 'm', html: '<p>❓ <strong>Q1</strong> - <strong>Deploy</strong>: Choose.</p><p>a) Canary</p>', text: '❓ **Q1** - **Deploy**: Choose.\na) Canary'}]}
        const {wrapper} = await mountSession(vi.fn(async () => jsonResponse(200, view)))
        await wrapper.get('[aria-label="Show Q1 in conversation"]').trigger('click')
        await flushPromises()
        expect(scroll).toHaveBeenLastCalledWith(0, destination)
        expect(wrapper.find('.answer-jump-space').exists()).toBe(needsSpace)
    })

    it("pauses follow when an on-screen question is placed, until jump to end", async () => {
        vi.spyOn(window, "scrollTo").mockImplementation(() => {})
        const text = "❓ **Q1** - **Deploy**: Choose.\na) Canary\n➡️ a: Safe"
        const view: TranscriptView = {...transcript, chat: {available: true, code: "available", message: ""}, entries: [{kind: "assistant", id: "question", timestamp: null, model: "m", html: "<p>❓ <strong>Q1</strong> - <strong>Deploy</strong>: Choose.</p><p>a) Canary<br>➡️ a: Safe</p>", text}]}
        const {wrapper} = await mountSession(vi.fn().mockResolvedValue(jsonResponse(200, view)))
        expect(wrapper.find('.question-highlight').exists()).toBe(true)
        await wrapper.get('[aria-label="Show Q1 in conversation"]').trigger('click')
        await flushPromises()
        expect(wrapper.find('.question-highlight').exists()).toBe(true)
        const indicator = wrapper.get('header button[aria-label^="Jump to end"]')
        expect(indicator.attributes('data-variant')).toBe('tonal')
        await indicator.trigger('click')
        await flushPromises()
        expect(indicator.attributes('data-variant')).toBe('text')
    })

    it.each([
        ['missing message DOM', ''],
        ['no matching question blocks', '<p>Other content</p>'],
    ])("opens at the end when pending questions have %s", async (_reason, html) => {
        const scroll = vi.spyOn(window, 'scrollTo').mockImplementation(() => {})
        Object.defineProperty(document.documentElement, 'scrollHeight', {value: 5000, configurable: true})
        vi.spyOn(Element.prototype, 'getBoundingClientRect').mockImplementation(function (this: Element) {
            return {top: 0, bottom: this.classList.contains('transcript') ? 4000 : 0} as DOMRect
        })
        const view: TranscriptView = {...transcript, chat: {available: true, code: 'available', message: ''}, entries: [{kind: 'assistant', id: 'question', timestamp: null, model: 'm', html, text: '❓ **Q1** - **Deploy**: Choose.\na) Canary'}]}
        const {wrapper} = await mountSession(vi.fn(async () => jsonResponse(200, view)))
        expect(wrapper.find('[aria-label="Show Q1 in conversation"]').exists()).toBe(true)
        expect(scroll).toHaveBeenCalledWith(0, 4000 - window.innerHeight)
        expect(wrapper.find('.question-highlight').exists()).toBe(false)
    })

    it("positions pending questions without depending on a delayed visibility event", async () => {
        const quietComposer = defineComponent({
            setup(_props, {expose}) {
                // A visible composer whose post-flush notification has not arrived yet.
                expose({visibleQuestion: () => 0})
                return () => h('div')
            },
        })
        updateSettings({readerSpeed: "off"})
        vi.spyOn(Element.prototype, "getBoundingClientRect").mockImplementation(function (this: Element) {
            return this.closest('.prose') ? new DOMRect(0, 1000, 400, 900) : new DOMRect()
        })
        const scroll = vi.spyOn(window, 'scrollTo').mockImplementation(() => {})
        const view: TranscriptView = {...transcript, chat: {available: true, code: 'available', message: ''}, entries: [{kind: 'assistant', id: 'question', timestamp: null, model: 'm', html: '<p>❓ <strong>Q1</strong> - <strong>Deploy</strong>: Choose.</p><p>a) Canary</p>', text: '❓ **Q1** - **Deploy**: Choose.\na) Canary'}]}
        await mountSession(vi.fn(async () => jsonResponse(200, view)), undefined, quietComposer)
        expect(scroll.mock.calls).toEqual([[0, 1000]])
        expect(document.querySelector('.question-highlight')?.textContent).toContain('Deploy')
    })

    it("highlights the title-bar indicator when the transcript end is off screen", async () => {
        vi.spyOn(Element.prototype, "getBoundingClientRect").mockImplementation(function (this: Element) {
            return {top: 0, bottom: this.classList.contains("transcript") ? 3000 : 120} as DOMRect
        })
        const {wrapper} = await mountSession(vi.fn().mockResolvedValue(jsonResponse(200, transcript)))
        expect(wrapper.get('header button[aria-label^="Jump to end"]').attributes("data-variant")).toBe("tonal")
        expect(wrapper.find(".jump-latest").exists()).toBe(false)
    })

    it("says the session was not found on a 404", async () => {
        const {wrapper} = await mountSession(vi.fn().mockResolvedValue(jsonResponse(404, {detail: "x"})))
        expect(wrapper.text()).toContain("Session not found")
        expect(wrapper.get("h1").text()).toBe("Session")
        expect(wrapper.text()).not.toContain("Loading…")
        expect(wrapper.get(".notice").classes()).toContain("ui-notice")
    })

    it("links back to the repository", async () => {
        const {wrapper, router} = await mountSession(
            vi.fn().mockResolvedValue(jsonResponse(200, transcript)),
        )
        await wrapper.get('a[href="/repos/alpha"]').trigger("click")
        await flushPromises()
        expect(router.currentRoute.value.name).toBe("repo")
        expect(router.currentRoute.value.params.prefix).toBe("alpha")
    })

    describe("container card in the gutter", () => {
        function cardDashboard() {
            const dashboard = new Dashboard(() => ({start() {}, stop() {}, send() {}}))
            dashboard.state.view = snapshotOf([repoGroup("alpha", container("box"))]).view
            dashboard.state.connected = true
            return dashboard
        }

        it("shows the session's container card outside the transcript until opted out", async () => {
            reloadSettings()
            const {wrapper} = await mountSession(vi.fn(async () => jsonResponse(200, transcript)), cardDashboard())
            expect(wrapper.find("[data-session-container-card]").exists()).toBe(true)
            expect(wrapper.find(".page [data-session-container-card]").exists()).toBe(false)
            updateSettings({sessionContainerCard: false})
            await flushPromises()
            expect(wrapper.find("[data-session-container-card]").exists()).toBe(false)
            updateSettings({sessionContainerCard: true})
            wrapper.unmount()
        })

        it("also shows on a subagent conversation", async () => {
            updateSettings({sessionContainerCard: true})
            const dashboard = cardDashboard()
            setToken("tok")
            vi.stubGlobal("fetch", withDashboardMode(async (input) => String(input).endsWith("/summary") ? Response.json({...transcript, container: "box"}) : jsonResponse(200, transcript)))
            const router = createAppRouter(createMemoryHistory())
            await router.push("/repos/alpha/sessions/claude/s-1/subagents/a1")
            await router.isReady()
            const wrapper = mount(SessionView, {global: {plugins: [router], provide: {[DASHBOARD as symbol]: dashboard}}, attachTo: document.body})
            await flushPromises()
            expect(wrapper.find("[data-session-container-card]").exists()).toBe(true)
        })
    })
})
