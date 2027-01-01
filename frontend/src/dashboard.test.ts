import {describe, expect, it, vi} from "vitest"
import {clearToken, NO_LOGIN_TOKEN, setToken} from "./api"
import {Dashboard, busyContainer, type SocketLike} from "./dashboard"
import {dashboardNotificationRows} from "./actionNotifications"
import {PROTOCOL_VERSION, type ActionEntry, type ClientMessage, type FollowKey, type ServerMessage} from "./protocol"
import type {SocketHandlers} from "./socket"
import {container, repoGroup, snapshotOf} from './test-builders'
import {CONTEXT_SAMPLES} from './components/ui/context-samples'

class FakeSocket implements SocketLike {
    sent: ClientMessage[] = []
    started = false
    constructor(readonly handlers: SocketHandlers) {}
    start() {
        this.started = true
    }
    stop() {
        this.started = false
    }
    /** False models the socket refusing a send (closed or still connecting). */
    accepting = true
    send(message: ClientMessage) {
        if (!this.accepting) return false
        this.sent.push(message)
        return true
    }
    hello() {
        this.handlers.onConnectionChange?.(true)
        this.handlers.onMessage({type: "hello", v: PROTOCOL_VERSION, device_name: "boox", view_timeout_seconds: 70})
    }
    drop() {
        this.handlers.onConnectionChange?.(false)
    }
    deliver(message: ServerMessage) {
        this.handlers.onMessage(message)
    }
}

function setup() {
    const sockets: FakeSocket[] = []
    const dashboard = new Dashboard((handlers) => {
        const socket = new FakeSocket(handlers)
        sockets.push(socket)
        return socket
    })
    return {dashboard, sockets}
}

const key: FollowKey = {prefix: "alpha", agent: "claude", session_id: "s-1", subagent_id: null}
const entry = {kind: "assistant", id: "a9", timestamp: null, html: "<p>new</p>", model: null} as const

describe('Member output deltas', () => {
    it('appends and resets member output and requests replay for invalid offsets', () => {
        const {dashboard, sockets} = setup()
        dashboard.start()
        const socket = sockets[0]!
        socket.hello()
        socket.deliver({type: 'action_state', v: PROTOCOL_VERSION, entries: [{entry_id: 3, argv: [], target: 'box', origin: 'web', state: 'running', finished: false, member_progress: {box: {state: 'running', output: '😀'}}}]})
        socket.deliver({type: 'action_output', v: PROTOCOL_VERSION, outputs: [{entry_id: 3, member: 'box', offset: 2, text: 'x', reset: false}]})
        expect(dashboard.state.actionEntries[0]!.member_progress!.box!.output).toBe('😀x')
        socket.deliver({type: 'action_output', v: PROTOCOL_VERSION, outputs: [{entry_id: 3, member: 'box', offset: 0, text: 'new', reset: true}]})
        expect(dashboard.state.actionEntries[0]!.member_progress!.box!.output).toBe('new')
        socket.deliver({type: 'action_output', v: PROTOCOL_VERSION, outputs: [{entry_id: 3, member: 'box', offset: 9, text: 'bad', reset: false}]})
        expect(socket.sent.at(-1)).toEqual({type: 'get_action_state', v: PROTOCOL_VERSION})
        expect(dashboard.state.actionEntries[0]!.member_progress!.box!.output).toBe('new')
        socket.sent.length = 0
        socket.deliver({type: 'action_output', v: PROTOCOL_VERSION, outputs: [{entry_id: 3, member: 'box', offset: 1, text: 'wrong', reset: false}]})
        expect(socket.sent.at(-1)).toEqual({type: 'get_action_state', v: PROTOCOL_VERSION})
        socket.sent.length = 0
        socket.deliver({type: 'action_output', v: PROTOCOL_VERSION, outputs: [{entry_id: 3, member: 'missing', offset: 0, text: 'x', reset: false}]})
        expect(socket.sent.at(-1)).toEqual({type: 'get_action_state', v: PROTOCOL_VERSION})
    })
})

describe('View settings writes', () => {
    it('combines pending sort and column changes and ignores superseded replies', () => {
        const {dashboard, sockets} = setup()
        dashboard.start()
        const socket = sockets[0]!
        socket.hello()
        const original = {type: 'view_settings' as const, v: PROTOCOL_VERSION, columns: ['name', 'cpu'], sort_field: null, sort_desc: false, fields: [
            {name: 'name', label: 'NAME', sortable: true, sort_desc_first: false},
        ]}
        socket.deliver(original)
        dashboard.sortViewBy('name')
        const first = socket.sent.at(-1)! as {request_id: string}
        dashboard.saveViewColumns(['name', 'state'])
        expect(socket.sent.at(-1)).toMatchObject({columns: ['name', 'state'], sort_field: 'name', sort_desc: false})
        dashboard.sortViewBy('name')
        const latest = socket.sent.at(-1)! as {request_id: string}
        expect(latest).toMatchObject({columns: ['name', 'state'], sort_field: 'name', sort_desc: true})
        socket.deliver({...original, request_id: latest.request_id, columns: ['name', 'state'], sort_field: 'name', sort_desc: true})
        socket.deliver({...original, request_id: first.request_id, sort_field: 'name'})
        expect(dashboard.state.viewSettings).toMatchObject({columns: ['name', 'state'], sort_field: 'name', sort_desc: true})
        dashboard.stop()
    })
    it('tracks the latest write and reports rejection and disconnection', () => {
        const {dashboard, sockets} = setup()
        dashboard.start()
        dashboard.saveViewSettings(['name'], null, false)
        expect(dashboard.state.viewSettingsError).toMatch(/disconnected/i)
        const socket = sockets[0]!
        socket.hello()
        dashboard.saveViewSettings(['name', 'cpu'], null, false)
        const first = socket.sent.at(-1)! as {request_id: string}
        dashboard.saveViewSettings(['name', 'cpu', 'state'], null, false)
        const second = socket.sent.at(-1)! as {request_id: string}
        expect(second.request_id).not.toBe(first.request_id)
        socket.deliver({type: 'view_settings', v: PROTOCOL_VERSION, request_id: first.request_id, columns: ['name', 'cpu'], sort_field: null, sort_desc: false, fields: []})
        expect(dashboard.state.viewSettingsPending).toBe(true)
        socket.deliver({type: 'view_settings_error', v: PROTOCOL_VERSION, request_id: second.request_id, message: 'Rejected'})
        expect(dashboard.state.viewSettingsError).toBe('Rejected')
        expect(dashboard.state.viewSettingsPending).toBe(false)
        dashboard.stop()
    })
})

describe('Dashboard view timeout', () => {
    it('uses the server timeout rather than abandoning a slow view', () => {
        vi.useFakeTimers()
        const {dashboard, sockets} = setup()
        dashboard.start()
        const socket = sockets[0]!
        socket.hello()
        const receive = vi.fn()
        dashboard.actionView('outbox', 'box', receive)
        vi.advanceTimersByTime(6001)
        expect(receive).not.toHaveBeenCalled()
        vi.advanceTimersByTime(63999)
        expect(receive).toHaveBeenCalledWith(expect.objectContaining({error: 'View request timed out; refresh to retry'}))
        dashboard.stop()
        vi.useRealTimers()
    })
})

describe('Clear finished', () => {
    it('sends one batch and restores only rejected rows with their reason', () => {
        const {dashboard, sockets} = setup()
        dashboard.start()
        const socket = sockets[0]!
        socket.hello()
        dashboard.clearFinished([12, 13], ['notice'], ['box'])
        expect(dashboard.state.clearingFinished).toBe(true)
        expect(dashboard.state.pendingDismiss).toEqual(['entry:12', 'entry:13', 'notice:notice', 'job:box'])
        const request = socket.sent.at(-1)!
        expect(request).toMatchObject({type: 'clear_finished', entry_ids: [12, 13], notice_keys: ['notice'], job_targets: ['box']})
        socket.deliver({type: 'clear_finished_result', v: PROTOCOL_VERSION, request_id: (request as {request_id: string}).request_id,
            entry_rejections: {'13': 'Outside scope'}, notice_rejections: {}, job_rejections: {'box': 'Job still running'}})
        expect(dashboard.state.clearingFinished).toBe(false)
        // entry:12 is in no action list any more; the notice waits for a list.
        expect(dashboard.state.pendingDismiss).toEqual(['notice:notice'])
        expect(dashboard.state.dismissReasons).toEqual({'entry:13': 'Outside scope', 'job:box': 'Job still running'})
        dashboard.stop()
    })
})

describe('Dashboard quota refresh', () => {
    it('settles completion on success, failure and disconnect, but never after cancellation', () => {
        const {dashboard, sockets} = setup()
        dashboard.start()
        const socket = sockets[0]!
        socket.hello()
        const complete = vi.fn()
        const request = () => (socket.sent.at(-1) as {request_id: string}).request_id
        const reply = (id: string, error: string | null) => socket.deliver({type: 'action_view', v: PROTOCOL_VERSION, request_id: id, rows: [], error, add: null})
        dashboard.refreshQuota(complete)
        reply(request(), null)
        expect(complete).toHaveBeenLastCalledWith(null)
        dashboard.refreshQuota(complete)
        reply(request(), 'Refused')
        expect(complete).toHaveBeenLastCalledWith('Refused')
        const cancel = dashboard.refreshQuota(complete)
        const cancelledId = request()
        cancel()
        reply(cancelledId, null)
        expect(complete).toHaveBeenCalledTimes(2)
        dashboard.refreshQuota(complete)
        socket.drop()
        expect(complete).toHaveBeenCalledTimes(3)
        expect(complete).toHaveBeenLastCalledWith(expect.stringContaining('disconnected'))
        dashboard.stop()
    })
    it('does not replace a newer account observation with a late overlapping refresh', () => {
        const {dashboard, sockets} = setup()
        dashboard.start()
        const socket = sockets[0]!
        socket.hello()
        socket.deliver({type: 'front_page', v: PROTOCOL_VERSION, view: {seq: 1, gathered_at: '', stale: false, stale_reason: null, columns: [], repos: [], quota: []}})
        dashboard.refreshQuota()
        const first = socket.sent.at(-1) as {request_id: string}
        dashboard.refreshQuota()
        const second = socket.sent.at(-1) as {request_id: string}
        const row = {agent: 'claude', account: 'work', group: null, repos: [], containers: ['box'], observed_at: '2026-12-04T12:00:00Z', windows: []}
        socket.deliver({type: 'action_view', v: PROTOCOL_VERSION, request_id: second.request_id, rows: [row] as never, error: null, add: null})
        socket.deliver({type: 'action_view', v: PROTOCOL_VERSION, request_id: first.request_id, rows: [{...row, observed_at: '2026-12-04T11:00:00Z'}] as never, error: null, add: null})
        expect(dashboard.state.view?.quota).toEqual([row])
        dashboard.stop()
    })
    it('does not restore a signed-out account from an older refresh reply', () => {
        const {dashboard, sockets} = setup()
        dashboard.start()
        const socket = sockets[0]!
        socket.hello()
        socket.deliver({type: 'front_page', v: PROTOCOL_VERSION, view: {seq: 1, gathered_at: '', stale: false, stale_reason: null, columns: [], repos: [], quota: []}})
        const request = () => (socket.sent.at(-1) as {request_id: string}).request_id
        const row = {agent: 'codex', account: 'work', group: null, repos: [], containers: ['box'], observed_at: '2026-12-04T12:00:00Z', windows: []}
        dashboard.refreshQuota()
        const beforeLogout = request()
        const complete = vi.fn()
        dashboard.refreshQuota(complete)
        socket.deliver({type: 'action_view', v: PROTOCOL_VERSION, request_id: request(), rows: [], error: null, add: null})
        expect(complete).toHaveBeenCalledWith(null)
        socket.deliver({type: 'action_view', v: PROTOCOL_VERSION, request_id: beforeLogout, rows: [row] as never, error: null, add: null})
        expect(dashboard.state.view?.quota).toEqual([])
        dashboard.stop()
    })
    it.each(['container', 'live session'])('keeps fresh scoped %s quota when an older gather arrives after the request', source => {
        const {dashboard, sockets} = setup()
        dashboard.start()
        const socket = sockets[0]!
        socket.hello()
        const card = source === 'live session' ? {sessions: [{quota_account: ['codex', 'work', null]}]} : undefined
        const old = {seq: 1, gathered_at: '2026-12-01T00:00:00Z', stale: false, stale_reason: null, repos: [{prefix: 'alpha', containers: [{name: 'box', card}]}], quota: []} as never
        socket.deliver({type: 'front_page', v: PROTOCOL_VERSION, view: structuredClone(old)})
        dashboard.refreshQuota()
        const request = socket.sent.find(m => m.type === 'get_action_view' && m.view === 'quota')!
        const row = {agent: 'codex', account: 'work', group: null, repos: ['alpha'], containers: source === 'live session' ? [] : ['box'], observed_at: '2026-12-03T00:00:00Z', windows: []}
        socket.deliver({type: 'action_view', v: PROTOCOL_VERSION, request_id: (request as {request_id: string}).request_id, rows: [row] as never, error: null, add: null})
        expect(dashboard.state.view?.quota).toEqual([row])
        socket.deliver({type: 'front_page', v: PROTOCOL_VERSION, view: structuredClone(old)})
        expect(dashboard.state.view?.quota).toEqual([row])
        socket.deliver({type: 'front_page', v: PROTOCOL_VERSION, view: {seq: 2, gathered_at: '2026-12-03T00:00:00Z', stale: false, stale_reason: null, repos: [], quota: []} as never})
        expect(dashboard.state.view?.quota).toEqual([])
        dashboard.stop()
    })
})

describe("Dashboard file roots", () => {
    it("discards pending roots and queued refreshes after stop, then fetches fresh roots on restart", async () => {
        let finish!: (response: Response) => void
        const fetchMock = vi.fn((url: string) => url === "/api/files/roots"
            ? new Promise<Response>(resolve => { finish = resolve }) : new Promise<Response>(() => {}))
        const rootsCalls = () => fetchMock.mock.calls.filter(([url]) => url === "/api/files/roots")
        vi.stubGlobal("fetch", fetchMock)
        const {dashboard, sockets} = setup()
        dashboard.start()
        sockets[0].hello()
        sockets[0].deliver({type: "front_page", v: PROTOCOL_VERSION, view: {repos: [], updated_at: null} as never})
        sockets[0].deliver({type: "front_page", v: PROTOCOL_VERSION, view: {repos: [{containers: [{name: "new", state: "Running"}]}]} as never})
        dashboard.stop()
        finish(new Response(JSON.stringify({containers: [{name: "old", path: "/old", state: "Running"}]})))
        await new Promise(resolve => setTimeout(resolve, 0))
        expect(dashboard.state.fileRoots).toBeNull()
        expect(rootsCalls()).toHaveLength(1)
        dashboard.start()
        sockets[1].hello()
        finish(new Response(JSON.stringify({containers: [{name: "new", path: "/new", state: "Running"}]})))
        await new Promise(resolve => setTimeout(resolve, 0))
        expect(dashboard.state.fileRoots?.[0].name).toBe("new")
        expect(rootsCalls()).toHaveLength(2)
        dashboard.stop()
        vi.unstubAllGlobals()
    })
    it("shares one roots request and hides files on a disabled server", async () => {
        const fetchMock = vi.fn(async () => new Response("", {status: 404}))
        vi.stubGlobal("fetch", fetchMock)
        const {dashboard} = setup()
        dashboard.start()
        await Promise.all([dashboard.loadFileRoots(), dashboard.loadFileRoots()])
        expect(fetchMock).toHaveBeenCalledTimes(1)
        expect(dashboard.state.fileRoots).toBeNull()
    })
})

describe("Dashboard notification settings", () => {
    const settingsCalls = (fetchMock: ReturnType<typeof vi.fn>) =>
        fetchMock.mock.calls.filter(([url]) => url === '/api/session/notifications')

    it("asks for this login's notification settings only once the socket has authenticated", async () => {
        const fetchMock = vi.fn(async (url: string) => new Response(JSON.stringify(url === '/api/session/notifications'
            ? {browser_enabled: true, enabled_types: ['waiting']} : {containers: []})))
        vi.stubGlobal("fetch", fetchMock)
        setToken("secret")
        const {dashboard, sockets} = setup()
        dashboard.start()
        await new Promise(resolve => setTimeout(resolve, 0))
        // A revoked token never gets a hello, so it must not fire a request that 401s.
        expect(settingsCalls(fetchMock)).toEqual([])
        sockets[0].hello()
        await new Promise(resolve => setTimeout(resolve, 0))
        expect(settingsCalls(fetchMock)).toHaveLength(1)
        expect(dashboard.state.notificationSettings).toEqual({browser_enabled: true, enabled_types: ['waiting']})
        dashboard.stop()
        clearToken()
        vi.unstubAllGlobals()
    })

    it("asks nothing of a server running without login and says why settings are off", async () => {
        const fetchMock = vi.fn(async () => new Response(JSON.stringify({containers: []})))
        vi.stubGlobal("fetch", fetchMock)
        setToken(NO_LOGIN_TOKEN)
        const {dashboard, sockets} = setup()
        dashboard.start()
        sockets[0].hello()
        await dashboard.loadNotificationSettings()
        expect(settingsCalls(fetchMock)).toEqual([])
        expect(dashboard.state.notificationSettings).toBeNull()
        expect(dashboard.state.notificationSettingsError).toContain("without login")
        dashboard.stop()
        clearToken()
        vi.unstubAllGlobals()
    })
})

describe("Dashboard optimistic dismissal", () => {
    const finished: ActionEntry = {entry_id: 3, argv: ["git", "pull"], target: "child-1", origin: "Phone", state: "done", finished: true}
    const notice = {key: "n1", type: "agent" as const, container: "alpha-one", session: null, title: "Built", body: null, created_at: "2026-11-28T12:00:00Z", resolved: false, prefix: "alpha", repo_root: null, agent: null, source: null}
    function ready() {
        const {dashboard, sockets} = setup()
        dashboard.start()
        const socket = sockets[0]!
        socket.hello()
        dashboard.state.actionsDisabled = false
        socket.deliver({type: "action_state", v: PROTOCOL_VERSION, entries: [finished]})
        socket.deliver({type: "notifications", v: PROTOCOL_VERSION, entries: [notice]})
        return {dashboard, socket}
    }
    const keys = (dashboard: Dashboard) => dashboardNotificationRows(dashboard.state).map(row => row.key)

    it("hides a dismissed entry before any server reply and forgets the id once the server drops it", () => {
        const {dashboard, socket} = ready()
        expect(keys(dashboard)).toContain("entry:3")
        dashboard.dismissActions(3)
        expect(keys(dashboard)).not.toContain("entry:3")
        // A broadcast still listing it (sent before the server handled the request) keeps it hidden.
        socket.deliver({type: "action_state", v: PROTOCOL_VERSION, entries: [finished]})
        expect(keys(dashboard)).not.toContain("entry:3")
        socket.deliver({type: "action_state", v: PROTOCOL_VERSION, entries: []})
        expect(dashboard.state.pendingDismiss).toContain('entry:3')
    })

    it("keeps a dismissed row hidden when the server never answers", () => {
        vi.useFakeTimers()
        try {
            const {dashboard} = ready()
            dashboard.dismissActions(3)
            expect(keys(dashboard)).not.toContain("entry:3")
            vi.advanceTimersByTime(10_000)
            expect(keys(dashboard)).not.toContain("entry:3")
            expect(dashboard.state.actionNotice).toBeNull()
        } finally {
            vi.useRealTimers()
        }
    })

    it("hides the entry's own notice with it until the server resolves that too", () => {
        const {dashboard, socket} = ready()
        const own = {...notice, key: JSON.stringify(["action", "3"]), title: "git pull finished"}
        socket.deliver({type: "notifications", v: PROTOCOL_VERSION, entries: [own]})
        // Without the entry row, an unresolved notice would pop up as its own row.
        dashboard.dismissActions(3)
        socket.deliver({type: "action_state", v: PROTOCOL_VERSION, entries: []})
        expect(keys(dashboard).filter(key => key !== "notice:n1")).toEqual([])
        socket.deliver({type: "notifications", v: PROTOCOL_VERSION, entries: [{...own, resolved: true}, notice]})
        expect(dashboard.state.pendingDismiss).toContain('entry:3')
    })

    it("shows a new job on a container after dismissing its previous job", () => {
        const {dashboard, socket} = ready()
        const page = (identity: string) => ({seq: 1, gathered_at: '', stale: false, stale_reason: null, columns: [], repos: [{prefix: 'alpha', containers: [{name: 'box', short_name: 'box', agent: null, state: 'Running', phase: null, cells: [], depth: 0, orchestrator: false, child_count: 0, child: null, job: {identity, label: 'failed', failed: true}}]}]})
        socket.deliver({type: 'front_page', v: PROTOCOL_VERSION, view: page('old')})
        dashboard.clearFinished([], [], ['box'])
        expect(keys(dashboard)).not.toContain('job:box')
        socket.deliver({type: 'front_page', v: PROTOCOL_VERSION, view: page('new')})
        expect(keys(dashboard)).toContain('job:box')
    })

    it("never replays a job dismissal against a replacement job after reconnect", () => {
        const {dashboard, socket} = ready()
        const page = (identity: string) => ({seq: 1, gathered_at: '', stale: false, stale_reason: null, columns: [], repos: [{prefix: 'alpha', containers: [{name: 'box', short_name: 'box', agent: null, state: 'Running', phase: null, cells: [], depth: 0, orchestrator: false, child_count: 0, child: null, job: {identity, label: 'failed', failed: true}}]}]})
        socket.deliver({type: 'front_page', v: PROTOCOL_VERSION, view: page('old')})
        dashboard.clearFinished([3], [], ['box'])
        socket.drop()
        socket.hello()
        const replay = socket.sent.filter(m => m.type === 'clear_finished').at(-1)!
        expect(replay.job_targets).toEqual(['box'])
        expect(replay.job_identities).toEqual({box: 'old'})
        expect(dashboard.state.pendingDismiss).toContain('job:box')
        expect(replay.entry_ids).toEqual([3])
        socket.deliver({type: 'front_page', v: PROTOCOL_VERSION, view: page('new')})
        expect(keys(dashboard)).toContain('job:box')
    })

    it("resends a pending batch after reconnect", () => {
        const {dashboard, socket} = ready()
        dashboard.clearFinished([3], ['n1'], [])
        socket.drop()
        socket.hello()
        const requests = socket.sent.filter(m => m.type === 'clear_finished')
        expect(requests).toHaveLength(2)
        expect(requests[1]).toEqual(requests[0])
        expect(dashboard.state.clearingFinished).toBe(true)
    })

    it("keeps a dismissed row hidden through absent and stale snapshots", () => {
        const {dashboard, socket} = ready()
        dashboard.dismissActions(3)
        socket.deliver({type: 'action_state', v: PROTOCOL_VERSION, entries: []})
        socket.deliver({type: 'action_state', v: PROTOCOL_VERSION, entries: [finished]})
        expect(keys(dashboard)).not.toContain('entry:3')
    })

    it("resends an unacknowledged dismissal after reconnect and shows refusal", () => {
        const {dashboard, socket} = ready()
        dashboard.dismissActions(3)
        const first = socket.sent.filter(m => m.type === 'dismiss_actions').at(-1)!
        socket.drop()
        socket.hello()
        const requests = socket.sent.filter(m => m.type === 'dismiss_actions')
        expect(requests).toHaveLength(2)
        expect(requests[1]!.entry_id).toBe(3)
        expect(keys(dashboard)).not.toContain('entry:3')
        socket.deliver({type: 'dismiss_result', v: PROTOCOL_VERSION, request_id: requests[1]!.request_id, removed: [], refused: {'3': 'refused'}})
        expect(keys(dashboard)).toContain('entry:3')
        expect(dashboard.state.actionNotice).toBe('refused')
        expect(first.request_id).toBeTruthy()
    })

    it("resends an unacknowledged notice resolution after reconnect", () => {
        const {dashboard, socket} = ready()
        dashboard.resolveNotification('n1')
        socket.drop()
        socket.hello()
        const requests = socket.sent.filter(m => m.type === 'resolve_notification')
        expect(requests).toHaveLength(2)
        expect(requests[1]!.key).toBe('n1')
        socket.deliver({type: 'notifications', v: PROTOCOL_VERSION, entries: [notice]})
        expect(keys(dashboard)).not.toContain('notice:n1')
        socket.deliver({type: 'resolve_result', v: PROTOCOL_VERSION, request_id: requests[1]!.request_id, removed: [], refused: {n1: 'refused'}})
        expect(keys(dashboard)).toContain('notice:n1')
    })

    it("keeps a dismissed entry hidden across a reconnect and a stale action list", () => {
        const {dashboard, socket} = ready()
        dashboard.dismissActions(3)
        socket.drop()
        socket.hello()
        expect(keys(dashboard)).not.toContain("entry:3")
        socket.deliver({type: "action_state", v: PROTOCOL_VERSION, entries: [finished]})
        expect(keys(dashboard)).not.toContain("entry:3")
        expect(dashboard.state.pendingDismiss).toContain("entry:3")
    })

    it("clears dismissal state on stop without starting settle timers", () => {
        vi.useFakeTimers()
        try {
            const {dashboard, socket} = ready()
            dashboard.resolveNotification("n1")
            socket.drop()
            socket.hello()
            expect(vi.getTimerCount()).toBe(0)
            dashboard.dismissActions(3)
            expect(vi.getTimerCount()).toBe(0)
            dashboard.stop()
            expect(vi.getTimerCount()).toBe(0)
            expect(dashboard.state.pendingDismiss).toEqual([])
        } finally {
            vi.useRealTimers()
        }
    })

    it("brings the entry back with the refusal when the server refuses the dismissal", () => {
        const {dashboard, socket} = ready()
        dashboard.dismissActions(3)
        const request = socket.sent.find(message => message.type === "dismiss_actions")!
        socket.deliver({type: "dismiss_result", v: PROTOCOL_VERSION, request_id: (request as {request_id: string}).request_id, removed: [], refused: {"3": "Entry is still running"}})
        expect(keys(dashboard)).toContain("entry:3")
        expect(dashboard.state.actionNotice).toBe("Entry is still running")
    })

    it("hides the entry's notice even when it is listed only after the dismissal, without a timeout error of its own", () => {
        vi.useFakeTimers()
        try {
            const {dashboard, socket} = ready()
            dashboard.dismissActions(3)
            const own = {...notice, key: JSON.stringify(["action", "3"]), title: "git pull finished"}
            socket.deliver({type: "notifications", v: PROTOCOL_VERSION, entries: [own]})
            expect(keys(dashboard)).not.toContain("notice:" + own.key)
            socket.deliver({type: "action_state", v: PROTOCOL_VERSION, entries: []})
            vi.advanceTimersByTime(10_000)
            expect(dashboard.state.actionNotice).toBeNull()
        } finally {
            vi.useRealTimers()
        }
    })

    it("does not let a stale reconnect wait restore a later dismissal", () => {
        vi.useFakeTimers()
        try {
            const {dashboard, socket} = ready()
            dashboard.dismissActions(3)
            socket.drop()
            socket.hello()
            vi.advanceTimersByTime(10_000)
            dashboard.dismissActions(3)
            socket.deliver({type: "action_state", v: PROTOCOL_VERSION, entries: [finished]})
            expect(keys(dashboard)).not.toContain("entry:3")
        } finally {
            vi.useRealTimers()
        }
    })

    it("brings the entry's own notice back with it on a refusal", () => {
        const {dashboard, socket} = ready()
        const own = {...notice, key: JSON.stringify(["action", "3"]), title: "git pull finished"}
        socket.deliver({type: "notifications", v: PROTOCOL_VERSION, entries: [own]})
        dashboard.dismissActions(3)
        expect(dashboard.state.pendingDismiss).toEqual(["entry:3", "notice:" + own.key])
        const request = socket.sent.find(message => message.type === "dismiss_actions")!
        socket.deliver({type: "action_rejected", v: PROTOCOL_VERSION, request_id: (request as {request_id: string}).request_id, reason: "no"})
        expect(dashboard.state.pendingDismiss).toEqual([])
    })

    it("brings the entry back with an error when the socket drops the request", () => {
        const {dashboard, socket} = ready()
        socket.accepting = false
        dashboard.dismissActions(3)
        expect(keys(dashboard)).toContain("entry:3")
        expect(dashboard.state.actionNotice).toMatch(/not connected/i)
    })

    it("shows a notice again when the service raises its key anew after an accepted resolution", () => {
        const {dashboard, socket} = ready()
        dashboard.resolveNotification("n1")
        const request = socket.sent.find(message => message.type === "resolve_notification") as {request_id: string}
        socket.deliver({type: "resolve_result", v: PROTOCOL_VERSION, request_id: request.request_id, removed: [], refused: {}})
        socket.deliver({type: "notifications", v: PROTOCOL_VERSION, entries: [{...notice, resolved: true}]})
        expect(dashboard.state.pendingDismiss).toEqual([])
        // The session waits again: the same key, unresolved.
        socket.deliver({type: "notifications", v: PROTOCOL_VERSION, entries: [notice]})
        expect(keys(dashboard)).toContain("notice:n1")
    })

    it("keeps an accepted resolution hidden, without a notice, through a stale unresolved list", () => {
        const {dashboard, socket} = ready()
        dashboard.resolveNotification("n1")
        const request = socket.sent.find(message => message.type === "resolve_notification") as {request_id: string}
        socket.deliver({type: "resolve_result", v: PROTOCOL_VERSION, request_id: request.request_id, removed: [], refused: {}})
        expect(keys(dashboard)).not.toContain("notice:n1")
        socket.deliver({type: "notifications", v: PROTOCOL_VERSION, entries: [notice]})
        expect(keys(dashboard)).not.toContain("notice:n1")
        expect(dashboard.state.actionNotice).toBeNull()
        socket.deliver({type: "notifications", v: PROTOCOL_VERSION, entries: [{...notice, resolved: true}]})
        socket.deliver({type: "notifications", v: PROTOCOL_VERSION, entries: [notice]})
        expect(keys(dashboard)).toContain("notice:n1")
    })

    it("keeps an accepted dismissal hidden, without a notice, then forgets it once the entry is gone", () => {
        const {dashboard, socket} = ready()
        dashboard.dismissActions(3)
        const request = socket.sent.find(message => message.type === "dismiss_actions") as {request_id: string}
        socket.deliver({type: "dismiss_result", v: PROTOCOL_VERSION, request_id: request.request_id, removed: [3], refused: {}})
        expect(keys(dashboard)).not.toContain("entry:3")
        expect(dashboard.state.actionNotice).toBeNull()
        socket.deliver({type: "action_state", v: PROTOCOL_VERSION, entries: [finished]})
        expect(keys(dashboard)).not.toContain("entry:3")
        socket.deliver({type: "action_state", v: PROTOCOL_VERSION, entries: []})
        socket.deliver({type: "notifications", v: PROTOCOL_VERSION, entries: [notice]})
        expect(dashboard.state.pendingDismiss).toEqual([])
    })

    it("forgets the rows of an accepted clear-finished batch once the lists drop them", () => {
        const {dashboard, socket} = ready()
        dashboard.clearFinished([3], ["n1"], [])
        const request = socket.sent.find(message => message.type === "clear_finished") as {request_id: string}
        socket.deliver({type: "clear_finished_result", v: PROTOCOL_VERSION, request_id: request.request_id, entry_rejections: {}, notice_rejections: {}, job_rejections: {}})
        socket.deliver({type: "action_state", v: PROTOCOL_VERSION, entries: []})
        socket.deliver({type: "notifications", v: PROTOCOL_VERSION, entries: [{...notice, resolved: true}]})
        expect(dashboard.state.pendingDismiss).toEqual([])
    })

    it("sends a row's X to the dismiss model, keeps the row listed for the archive, and reports a refusal", () => {
        const {dashboard, socket} = ready()
        dashboard.dismissNotification("n1")
        const request = socket.sent.find(message => message.type === "dismiss_notification") as {request_id: string; key: string; v: number}
        expect(request).toMatchObject({key: "n1", v: PROTOCOL_VERSION})
        // The row is archived, not removed: it is never hidden while the service decides.
        expect(keys(dashboard)).toContain("notice:n1")
        socket.deliver({type: "resolve_result", v: PROTOCOL_VERSION, request_id: request.request_id, removed: [], refused: {n1: "Notice unavailable or outside scope"}})
        expect(dashboard.state.actionNotice).toBe("Notice unavailable or outside scope")
        dashboard.state.actionNotice = null
        dashboard.dismissNotification("n1")
        const again = socket.sent.filter(message => message.type === "dismiss_notification").at(-1) as {request_id: string}
        socket.deliver({type: "resolve_result", v: PROTOCOL_VERSION, request_id: again.request_id, removed: ["n1"], refused: {}})
        expect(dashboard.state.actionNotice).toBeNull()
        socket.accepting = false
        dashboard.dismissNotification("n1")
        expect(dashboard.state.actionNotice).toMatch(/not connected/i)
    })

    it("restores a notice only when its matching resolution is refused", () => {
        const {dashboard, socket} = ready()
        dashboard.resolveNotification("n1")
        const request = socket.sent.find(message => message.type === "resolve_notification") as {request_id: string}
        socket.deliver({type: "resolve_result", v: PROTOCOL_VERSION, request_id: "other", removed: [], refused: {n1: "denied"}})
        expect(keys(dashboard)).not.toContain("notice:n1")
        socket.deliver({type: "resolve_result", v: PROTOCOL_VERSION, request_id: request.request_id, removed: [], refused: {n1: "denied"}})
        expect(keys(dashboard)).toContain("notice:n1")
        expect(dashboard.state.actionNotice).toBe("denied")
    })

    it("hides a resolved notice at once and restores it when the send fails", () => {
        const {dashboard, socket} = ready()
        dashboard.resolveNotification("n1")
        expect(keys(dashboard)).not.toContain("notice:n1")
        socket.deliver({type: "notifications", v: PROTOCOL_VERSION, entries: [{...notice, resolved: true}]})
        expect(dashboard.state.pendingDismiss).toContain('notice:n1')
        socket.deliver({type: "notifications", v: PROTOCOL_VERSION, entries: [notice]})
        socket.accepting = false
        dashboard.resolveNotification("n1")
        expect(keys(dashboard)).toContain("notice:n1")
        expect(dashboard.state.actionNotice).toMatch(/not connected/i)
    })
})

describe("Dashboard", () => {
    it('resolves only matching session question sources and clears stale notices on reconnect', () => {
        const {dashboard, sockets} = setup()
        dashboard.start()
        const socket = sockets[0]!
        socket.hello()
        const notice = {key: 'questions-1', type: 'questions' as const, container: 'alpha-one', session: 's-1', title: 'Questions', body: null, created_at: '2026-11-28T12:00:00Z', resolved: false, prefix: 'alpha', repo_root: null, agent: 'claude', source: 'message-1'}
        socket.deliver({type: 'notifications', v: PROTOCOL_VERSION, entries: [notice]})
        dashboard.dismissSessionQuestions('other', 'claude', 's-1', ['message-1'])
        expect(socket.sent.filter(message => message.type === 'resolve_notification')).toEqual([])
        dashboard.dismissSessionQuestions('alpha', 'claude', 's-1', ['message-1'])
        expect(socket.sent.filter(message => message.type === 'resolve_notification')).toEqual([
            {type: 'resolve_notification', v: PROTOCOL_VERSION, request_id: 'resolve-1', key: 'questions-1'},
        ])
        socket.drop()
        socket.hello()
        expect(dashboard.state.notifications).toEqual([])
        dashboard.stop()
    })

    it("opens one socket however often it is started, and tracks the front page", () => {
        const {dashboard, sockets} = setup()
        dashboard.start()
        dashboard.start()
        expect(sockets).toHaveLength(1)
        sockets[0].hello()
        expect(dashboard.state.connected).toBe(true)
        expect(dashboard.state.device).toBe("boox")
        sockets[0].deliver({type: "status", v: PROTOCOL_VERSION, message: "down"})
        expect(dashboard.state.status).toBe("down")
        dashboard.stop()
        expect(sockets[0].started).toBe(false)
        expect(dashboard.state.connected).toBe(false)
    })

    it('honours the chosen toast types for incoming notifications', () => {
        const {dashboard} = setup()
        const notice = {key: 'a', type: 'agent', container: 'box', session: null, prefix: '', agent: null, source: null, repo_root: null, title: 'Message', body: null, created_at: '2026-11-28T00:00:00Z', resolved: false} as const
        dashboard.state.notificationSettings = {browser_enabled: false, enabled_types: ['agent'], toast_types: []}
        dashboard.addNotificationToast(notice, 'Message')
        expect(dashboard.state.toasts).toEqual([])
        dashboard.state.notificationSettings.toast_types = ['agent']
        dashboard.addNotificationToast(notice, 'Message')
        expect(dashboard.state.toasts.map(t => [t.label, t.kind])).toEqual([['Message', 'message']])
    })

    it('bounds notification toasts and retains attention until explicitly dismissed', () => {
        vi.useFakeTimers()
        const {dashboard} = setup()
        const notice = {key: 'a', type: 'agent', container: 'box', session: null, prefix: '', agent: null, source: null, repo_root: null, title: 'Message', body: 'Hello', created_at: '2026-11-28T00:00:00Z', resolved: false} as const
        dashboard.addNotificationToast(notice, 'Message')
        dashboard.addNotificationToast({...notice, key: 'b'}, 'Second')
        dashboard.addNotificationToast({...notice, key: 'c'}, 'Third')
        dashboard.addNotificationToast({...notice, key: 'd'}, 'Fourth')
        expect(dashboard.state.toasts.map(t => t.label)).toEqual(['Second', 'Third', 'Fourth'])
        vi.advanceTimersByTime(60000)
        expect(dashboard.state.toasts.map(t => t.label)).toEqual(['Second', 'Third', 'Fourth'])
        for (const toast of [...dashboard.state.toasts]) dashboard.dismissToast(toast.entryId)
        expect(dashboard.state.toasts).toEqual([])
        dashboard.stop()
        vi.useRealTimers()
    })

    it('shows a running toast only in the initiating tab after one second', () => {
        vi.useFakeTimers()
        const {dashboard, sockets} = setup()
        const observer = setup()
        dashboard.start()
        observer.dashboard.start()
        observer.sockets[0]!.hello()
        const socket = sockets[0]!
        socket.hello()
        socket.deliver({type: 'action_menus', v: PROTOCOL_VERSION, disabled: false, repositories: {alpha: [{id: 'refresh', label: 'Refresh', section: '', danger: false}]}} as never)
        const start = (id: number) => {
            dashboard.runMenuItem('refresh')
            const run = socket.sent.filter(m => m.type === 'run_menu_item').at(-1) as {request_id: string}
            socket.deliver({type: 'action_started', v: PROTOCOL_VERSION, request_id: run.request_id, entry_id: id})
            return {entry_id: id, argv: ['refresh'], target: 'alpha', origin: 'web', state: 'running', finished: false}
        }
        const fast = start(7)
        socket.deliver({type: 'action_state', v: PROTOCOL_VERSION, entries: [fast]})
        socket.deliver({type: 'action_state', v: PROTOCOL_VERSION, entries: [{...fast, state: 'done', finished: true}]})
        vi.advanceTimersByTime(1000)
        expect(dashboard.state.activeAction).toBeNull()
        const slow = start(8)
        const update = {type: 'action_state' as const, v: PROTOCOL_VERSION, entries: [slow]}
        socket.deliver(update)
        observer.sockets[0]!.deliver(update)
        vi.advanceTimersByTime(999)
        expect(dashboard.state.toasts.some(toast => toast.kind === 'running')).toBe(false)
        vi.advanceTimersByTime(1)
        expect(dashboard.state.activeAction).toBeNull()
        const toast = dashboard.state.toasts.find(toast => toast.entryId === 8)
        expect(toast).toMatchObject({kind: 'running', showOutput: true})
        expect(observer.dashboard.state.toasts).toEqual([])
        socket.deliver({...update, entries: [{...slow, state: 'failed', finished: true, output: 'Fetch failed'}]})
        expect(dashboard.state.toasts.find(item => item.entryId === 8)).toBe(toast)
        expect(toast?.kind).toBe('failed')
        dashboard.stop()
        observer.dashboard.stop()
        vi.useRealTimers()
    })

    it.each(['Show diff', 'Job log', 'Autostart Status'])('opens %s immediately and keeps fast output open', label => {
        const {dashboard, sockets} = setup()
        dashboard.start()
        const socket = sockets[0]!
        socket.hello()
        socket.deliver({type: 'action_menus', v: PROTOCOL_VERSION, disabled: false, containers: {box: [{id: 'report', label, section: '', danger: false, target: 'box', output: true}]}})
        dashboard.runMenuItem('report')
        const request = socket.sent.find(msg => msg.type === 'run_menu_item')!
        expect(dashboard.state.pendingProgress?.requestId).toBe(request.request_id)
        socket.deliver({type: 'action_started', v: PROTOCOL_VERSION, request_id: request.request_id, entry_id: 7})
        socket.deliver({type: 'action_state', v: PROTOCOL_VERSION, entries: [{entry_id: 7, argv: ['report', 'box'], target: 'box', origin: 'web', state: 'done', finished: true, output: 'The requested report'}]})
        expect(dashboard.state.pendingProgress).toBeNull()
        expect(dashboard.state.activeAction).toBe(7)
        expect(dashboard.state.expandedActions[7]).toBe(true)
        expect(dashboard.state.toasts).toEqual([])
        dashboard.stop()
    })

    it('opens a running log on request and keeps it through completion', () => {
        vi.useFakeTimers()
        const {dashboard, sockets} = setup()
        try {
            dashboard.start()
            const socket = sockets[0]!
            socket.hello()
            dashboard.state.actionMenus = {box: [{id: 'refresh', label: 'Refresh', section: '', danger: false, target: 'box'}]}
            dashboard.runMenuItem('refresh')
            const request = socket.sent.find(msg => msg.type === 'run_menu_item')!
            socket.deliver({type: 'action_started', v: PROTOCOL_VERSION, request_id: request.request_id, entry_id: 7})
            const entry = {entry_id: 7, argv: ['fetch', 'box'], target: 'box', origin: 'web', state: 'running', finished: false}
            socket.deliver({type: 'action_state', v: PROTOCOL_VERSION, entries: [entry]})
            vi.advanceTimersByTime(1000)
            const toast = dashboard.state.toasts.find(toast => toast.entryId === 7)
            expect(toast).toMatchObject({kind: 'running', showOutput: true})
            dashboard.openToast(toast!.entryId)
            socket.deliver({type: 'action_state', v: PROTOCOL_VERSION, entries: [{...entry, state: 'done', finished: true, output: 'Fetched main'}]})
            expect(dashboard.state.activeAction).toBe(7)
            expect(dashboard.state.actionEntries.find(item => item.entry_id === dashboard.state.activeAction)?.output).toBe('Fetched main')
            expect(dashboard.state.toasts).toEqual([])
            const before = socket.sent.length
            dashboard.backgroundAction()
            expect(socket.sent.slice(before).some(msg => msg.type === 'stop_action')).toBe(false)
        } finally {
            dashboard.stop()
            vi.useRealTimers()
        }
    })

    it('runs a pending selection action in the background without opening a progress dialog', () => {
        vi.useFakeTimers()
        const {dashboard, sockets} = setup()
        try {
            dashboard.start()
            const socket = sockets[0]!
            socket.hello()
            dashboard.runBulkAction('restart', ['one', 'two'])
            const request = socket.sent.find(msg => msg.type === 'run_bulk_action')!
            vi.advanceTimersByTime(1000)
            expect(dashboard.state.pendingProgress).toBeNull()
            socket.deliver({type: 'action_started', v: PROTOCOL_VERSION, request_id: request.request_id, entry_id: 7, entry_ids: [7, 8]})
            const entries = [7, 8].map(entry_id => ({entry_id, batch_id: 99, argv: ['restart'], target: String(entry_id), origin: 'web', state: 'running', finished: false}))
            socket.deliver({type: 'action_state', v: PROTOCOL_VERSION, entries})
            vi.advanceTimersByTime(1000)
            expect(dashboard.state.activeAction).toBeNull()
            expect(dashboard.state.pendingProgress).toBeNull()
        } finally {
            dashboard.stop()
            vi.useRealTimers()
        }
    })

    it('updates one running batch toast in place, only in the initiating tab', () => {
        vi.useFakeTimers()
        const {dashboard, sockets} = setup()
        const observer = setup()
        try {
            dashboard.start()
            observer.dashboard.start()
            const socket = sockets[0]!
            const other = observer.sockets[0]!
            socket.hello()
            other.hello()
            dashboard.runBulkAction('restart', ['one', 'two', 'three'])
            const request = socket.sent.find(msg => msg.type === 'run_bulk_action')!
            socket.deliver({type: 'action_started', v: PROTOCOL_VERSION, request_id: request.request_id, entry_id: 7, entry_ids: [7, 8, 9]})
            const one = {entry_id: 7, batch_id: 99, batch_members: ['one'], argv: ['restart', 'one'], target: 'one', origin: 'web', state: 'running', finished: false}
            const two = {...one, entry_id: 8, batch_members: ['two'], argv: ['restart', 'two'], target: 'two'}
            const three = {...one, entry_id: 9, batch_members: ['three'], argv: ['restart', 'three'], target: 'three'}
            const replay = (entries: ActionEntry[]) => {
                socket.deliver({type: 'action_state', v: PROTOCOL_VERSION, entries})
                other.deliver({type: 'action_state', v: PROTOCOL_VERSION, entries})
            }
            // Even when the first target finishes quickly, a sibling keeps the batch running.
            const done = {...one, state: 'done', finished: true, output: 'Restarted one'}
            replay([three, two, one])
            vi.advanceTimersByTime(600)
            replay([three, two, done])
            expect(dashboard.state.toasts).toEqual([])
            vi.advanceTimersByTime(399)
            expect(dashboard.state.toasts).toEqual([])
            vi.advanceTimersByTime(1)
            expect(dashboard.state.toasts).toEqual([expect.objectContaining({kind: 'running', showOutput: true})])
            const [running] = dashboard.state.toasts
            expect(observer.dashboard.state.toasts).toEqual([])
            dashboard.openToast(8)
            expect(dashboard.state.activeAction).toBe(8)
            dashboard.backgroundAction()

            // An archived finished row can disappear before its sibling finishes.
            replay([three, two])
            socket.drop()
            socket.hello()
            const failures = [{...two, state: 'failed', finished: true, output: 'Restart failed on two'}, {...three, state: 'failed', finished: true}]
            replay(failures)
            expect(dashboard.state.toasts).toHaveLength(1)
            expect(dashboard.state.toasts[0]).toBe(running)
            expect(running).toMatchObject({kind: 'failed', detail: '1 succeeded · 2 failed'})
            // State-service notices are shared independently of the action state.
            const notice = {key: '["action","8"]', type: 'action_failed', container: 'two', session: null, prefix: '', agent: null, source: null, repo_root: null, title: 'Restart failed on two', body: null, created_at: '2026-12-21T00:00:00Z', resolved: false} as const
            dashboard.addNotificationToast(notice, notice.title)
            observer.dashboard.addNotificationToast(notice, notice.title)
            expect(dashboard.state.toasts).toEqual([running])
            expect(observer.dashboard.state.toasts).toEqual([expect.objectContaining({kind: 'failed', notice})])
            dashboard.openToast(running!.entryId)
            expect(dashboard.state.activeAction).toBe(8)
            observer.dashboard.dismissToast(observer.dashboard.state.toasts[0]!.entryId)
            observer.dashboard.addNotificationToast({...notice, key: '["action","9"]', container: 'three'}, 'Another failure')
            expect(observer.dashboard.state.toasts).toEqual([])
        } finally {
            dashboard.stop()
            observer.dashboard.stop()
            vi.useRealTimers()
        }
    })

    it('uses the ordinary result toast for one selected target', () => {
        const {dashboard, sockets} = setup()
        dashboard.start()
        const socket = sockets[0]!
        try {
            socket.hello()
            dashboard.state.notificationSettings = {browser_enabled: false, enabled_types: [], toast_types: ['action_succeeded']}
            dashboard.runBulkAction('restart', ['one'])
            const request = socket.sent.find(msg => msg.type === 'run_bulk_action')!
            socket.deliver({type: 'action_started', v: PROTOCOL_VERSION, request_id: request.request_id, entry_id: 7, entry_ids: [7]})
            socket.deliver({type: 'action_state', v: PROTOCOL_VERSION, entries: [{
                entry_id: 7, batch_id: 99, batch_members: ['one'], argv: ['restart', 'one'], target: 'one',
                origin: 'web', state: 'done', finished: true, status: 0,
            }]})
            expect(dashboard.state.toasts).toEqual([{entryId: 7, label: 'restart', kind: 'done', showOutput: true}])
        } finally {
            dashboard.stop()
        }
    })

    it('summarizes fast batch results per target and does not count unstarted targets as failures', () => {
        vi.useFakeTimers()
        const {dashboard, sockets} = setup()
        try {
            dashboard.start()
            const socket = sockets[0]!
            socket.hello()
            dashboard.runBulkAction('pull', ['one', 'two', 'three', 'four'])
            const request = socket.sent.find(msg => msg.type === 'run_bulk_action')!
            socket.deliver({type: 'action_started', v: PROTOCOL_VERSION, request_id: request.request_id, entry_id: 7, entry_ids: [7, 8]})
            const repo: ActionEntry = {
                entry_id: 7, batch_id: 99, batch_members: ['one', 'two', 'three'], argv: ['pull', 'one', 'two', 'three'],
                target: 'one, two, three', origin: 'web', state: 'failed', finished: true, status: 1,
                member_progress: {one: {state: 'done', output: 'Updated one'}, two: {state: 'failed', output: 'Conflict'}, three: {state: 'queued', output: ''}},
            }
            // A partial replay cannot tell us the outcome of an acknowledged sibling.
            socket.deliver({type: 'action_state', v: PROTOCOL_VERSION, entries: [repo]})
            expect(dashboard.state.toasts).toEqual([])
            const earlyNotice = {key: '["action","7"]', type: 'action_failed', container: repo.target, session: null, prefix: '', agent: null, source: null, repo_root: null, title: 'Pull failed', body: null, created_at: '2026-12-21T00:00:00Z', resolved: false} as const
            dashboard.addNotificationToast(earlyNotice, earlyNotice.title)
            expect(dashboard.state.toasts).toEqual([])
            const skipped: ActionEntry = {
                entry_id: 8, batch_id: 99, batch_members: ['four'], argv: ['pull', 'four'], target: 'four',
                origin: 'web', state: 'interrupted', finished: true, started_at: null, error: 'batch stopped',
            }
            socket.deliver({type: 'action_state', v: PROTOCOL_VERSION, entries: [repo, skipped]})
            vi.advanceTimersByTime(1000)
            expect(dashboard.state.toasts).toEqual([expect.objectContaining({kind: 'failed', detail: '1 succeeded · 1 failed · 2 not run', showOutput: true})])
        } finally {
            dashboard.stop()
            vi.useRealTimers()
        }
    })

    it("shows only the terminal result of a menu action", () => {
        vi.useFakeTimers()
        const {dashboard, sockets} = setup()
        dashboard.state.notificationSettings = {browser_enabled: false, enabled_types: [], toast_types: ['action_failed', 'action_succeeded']}
        dashboard.start()
        const socket = sockets[0]!
        socket.hello()
        socket.deliver({type: 'action_menus', v: PROTOCOL_VERSION, disabled: false, repositories: {alpha: [{id: 'refresh', label: 'Refresh from PR head', section: '', danger: false}]}} as never)
        dashboard.runMenuItem('refresh')
        const run = socket.sent.filter(m => m.type === 'run_menu_item').at(-1) as {request_id: string}
        socket.deliver({type: 'action_started', v: PROTOCOL_VERSION, request_id: run.request_id, entry_id: 7})
        socket.deliver({type: 'action_state', v: PROTOCOL_VERSION, entries: [{entry_id: 7, argv: ['refresh'], target: 'alpha', origin: 'web', state: 'running', finished: false}]})
        expect(dashboard.state.toasts).toEqual([])
        socket.deliver({type: 'action_state', v: PROTOCOL_VERSION, entries: [{entry_id: 7, argv: ['refresh'], target: 'alpha', origin: 'web', state: 'done', finished: true, status: 0}]})
        expect(dashboard.state.toasts[0]?.kind).toBe('done')
        const notice = {key: '["action","7"]', type: 'action_succeeded', container: 'alpha', session: null, prefix: 'alpha', agent: null, source: null, repo_root: '/repos/alpha', title: 'Action succeeded: refresh', body: null, created_at: '2026-11-28T00:00:00Z', resolved: false} as const
        dashboard.addNotificationToast(notice, notice.title)
        expect(dashboard.state.toasts).toHaveLength(1)
        dashboard.dismissToast(7)
        dashboard.addNotificationToast(notice, notice.title)
        expect(dashboard.state.toasts).toEqual([])
        dashboard.stop()
        vi.useRealTimers()
    })

    it.each(['done', 'failed'] as const)('honours the Toast choice for %s action results independently of Desktop', state => {
        const {dashboard, sockets} = setup()
        dashboard.start()
        const socket = sockets[0]!
        socket.hello()
        const type = state === 'done' ? 'action_succeeded' : 'action_failed'
        dashboard.state.notificationSettings = {browser_enabled: true, enabled_types: [type], toast_types: []}
        socket.deliver({type: 'action_menus', v: PROTOCOL_VERSION, disabled: false, repositories: {alpha: [{id: 'refresh', label: 'Refresh', section: '', danger: false}]}} as never)
        const finish = (entryId: number) => {
            dashboard.runMenuItem('refresh')
            const run = socket.sent.filter(m => m.type === 'run_menu_item').at(-1) as {request_id: string}
            socket.deliver({type: 'action_started', v: PROTOCOL_VERSION, request_id: run.request_id, entry_id: entryId})
            socket.deliver({type: 'action_state', v: PROTOCOL_VERSION, entries: [{entry_id: entryId, argv: ['refresh'], target: 'alpha', origin: 'web', state, finished: true, status: state === 'done' ? 0 : 1}]})
        }
        finish(7)
        expect(dashboard.state.toasts).toEqual([])
        dashboard.state.notificationSettings = {browser_enabled: false, enabled_types: [], toast_types: [type]}
        finish(8)
        expect(dashboard.state.toasts).toEqual([expect.objectContaining({entryId: 8, kind: state})])
        dashboard.stop()
    })

    it.each(['action_failed', null] as const)("clears a running toast when an unattended question arrives; result preference: %s", preference => {
        vi.useFakeTimers()
        const {dashboard, sockets} = setup()
        dashboard.start()
        const socket = sockets[0]!
        socket.hello()
        socket.deliver({type: 'action_menus', v: PROTOCOL_VERSION, disabled: false, repositories: {alpha: [{id: 'refresh', label: 'Refresh', section: '', danger: false}]}} as never)
        dashboard.runMenuItem('refresh')
        const run = socket.sent.filter(m => m.type === 'run_menu_item').at(-1) as {request_id: string}
        socket.deliver({type: 'action_started', v: PROTOCOL_VERSION, request_id: run.request_id, entry_id: 7})
        const entry = {entry_id: 7, argv: ['refresh'], target: 'alpha', origin: 'web', state: 'running', finished: false}
        dashboard.state.notificationSettings = {browser_enabled: false, enabled_types: [], toast_types: preference ? [preference] : []}
        socket.deliver({type: 'action_state', v: PROTOCOL_VERSION, entries: [entry]})
        vi.advanceTimersByTime(1000)
        expect(dashboard.state.toasts).toEqual([expect.objectContaining({kind: 'running'})])
        const question = {entry_id: 7, question_id: 1, prompt: {id: 1, kind: 'confirm' as const, question: 'Continue?', options: []}, can_answer: true, reason: null, show_now: false}
        socket.deliver({type: 'action_questions', v: PROTOCOL_VERSION, questions: [question]})
        expect(dashboard.state.toasts).toEqual([])
        expect(dashboard.state.activeQuestion).toBeNull()
        expect(dashboard.state.commandQuestions).toEqual([question])
        socket.deliver({type: 'action_questions', v: PROTOCOL_VERSION, questions: []})
        vi.advanceTimersByTime(1000)
        expect(dashboard.state.toasts).toEqual([])
        socket.deliver({type: 'action_state', v: PROTOCOL_VERSION, entries: [{...entry, state: 'failed', finished: true, status: 1}]})
        expect(dashboard.state.toasts.map(toast => toast.kind)).toEqual(preference ? ['failed'] : [])
        dashboard.stop()
        vi.useRealTimers()
    })

    it("limits toasts and retains failures while ongoing actions remain", () => {
        vi.useFakeTimers()
        const {dashboard, sockets} = setup()
        dashboard.state.notificationSettings = {browser_enabled: false, enabled_types: [], toast_types: ['action_failed', 'action_succeeded']}
        dashboard.start()
        const socket = sockets[0]!
        socket.hello()
        socket.deliver({type: 'action_menus', v: PROTOCOL_VERSION, disabled: false, repositories: {alpha: [{id: 'refresh', label: 'Refresh', section: '', danger: false}]}} as never)
        const entries: ActionEntry[] = []
        for (let id = 1; id <= 4; id++) {
            dashboard.runMenuItem('refresh')
            const run = socket.sent.filter(m => m.type === 'run_menu_item').at(-1) as {request_id: string}
            socket.deliver({type: 'action_started', v: PROTOCOL_VERSION, request_id: run.request_id, entry_id: id})
            entries.push({entry_id: id, argv: ['refresh'], target: 'alpha', origin: 'web', state: id === 1 ? 'failed' : 'done', finished: true, status: id === 1 ? 1 : 0})
            socket.deliver({type: 'action_state', v: PROTOCOL_VERSION, entries: [...entries]})
        }
        expect(dashboard.state.toasts.map(t => t.entryId)).toEqual([1, 3, 4])
        vi.advanceTimersByTime(60000)
        expect(dashboard.state.toasts.map(t => t.entryId)).toEqual([1, 3, 4])
        dashboard.dismissToast(1)
        expect(dashboard.state.toasts.map(t => t.entryId)).toEqual([3, 4])
        dashboard.openToast(3)
        expect(dashboard.state.activeAction).toBe(3)
        dashboard.stop()
        vi.useRealTimers()
    })

    it.each(['drawer', 'container', 'repo', 'host'] as const)('suppresses action attention already shown in %s without replay', where => {
        const {dashboard, sockets} = setup()
        dashboard.start()
        const socket = sockets[0]!
        socket.hello()
        dashboard.state.view = {repos: [{prefix: 'alpha', containers: [{name: 'alpha-one'}]}]} as never
        const target = where === 'host' ? 'Host' : where === 'repo' ? 'alpha' : 'alpha-one'
        dashboard.state.notificationMenuOpen = where === 'drawer'
        dashboard.setToastRoute({name: where === 'drawer' ? 'front' : where === 'host' ? 'front' : where, params: {name: target, prefix: target}})
        socket.deliver({type: 'action_menus', v: PROTOCOL_VERSION, disabled: false, repositories: {alpha: [{id: 'refresh', label: 'Refresh', section: '', danger: false}]}} as never)
        dashboard.runMenuItem('refresh')
        const run = socket.sent.filter(m => m.type === 'run_menu_item').at(-1) as {request_id: string}
        socket.deliver({type: 'action_started', v: PROTOCOL_VERSION, request_id: run.request_id, entry_id: 7})
        const failed = {entry_id: 7, argv: ['refresh'], target, origin: 'web', state: 'failed', finished: true, status: 1}
        socket.deliver({type: 'action_state', v: PROTOCOL_VERSION, entries: [failed]})
        expect(dashboard.state.toasts).toEqual([])
        dashboard.state.notificationMenuOpen = false
        dashboard.setToastRoute({name: 'elsewhere', params: {}})
        socket.deliver({type: 'action_state', v: PROTOCOL_VERSION, entries: [failed]})
        expect(dashboard.state.toasts).toEqual([])
        dashboard.stop()
    })

    it("suppresses action attention while the notification list is open, whatever surface hosts it", () => {
        const {dashboard, sockets} = setup()
        dashboard.start()
        const socket = sockets[0]!
        socket.hello()
        dashboard.state.view = {repos: [{prefix: 'alpha', containers: [{name: 'alpha-one'}]}]} as never
        dashboard.setToastRoute({name: 'elsewhere', params: {}})
        vi.spyOn(dashboard, 'notificationListOpen', 'get').mockReturnValue(true)
        socket.deliver({type: 'action_menus', v: PROTOCOL_VERSION, disabled: false, repositories: {alpha: [{id: 'refresh', label: 'Refresh', section: '', danger: false}]}} as never)
        dashboard.runMenuItem('refresh')
        const run = socket.sent.filter(m => m.type === 'run_menu_item').at(-1) as {request_id: string}
        socket.deliver({type: 'action_started', v: PROTOCOL_VERSION, request_id: run.request_id, entry_id: 7})
        const failed = {entry_id: 7, argv: ['refresh'], target: 'alpha-one', origin: 'web', state: 'failed', finished: true, status: 1}
        socket.deliver({type: 'action_state', v: PROTOCOL_VERSION, entries: [failed]})
        expect(dashboard.state.notificationMenuOpen).toBe(false)
        expect(dashboard.state.toasts).toEqual([])
        dashboard.stop()
    })

    it("reports a refused report-style request", () => {
        const {dashboard, sockets} = setup()
        dashboard.start()
        sockets[0].hello()
        const item = {id: "doctor-id", label: "Doctor", section: "Repository/Maintenance", danger: false}
        sockets[0].deliver({type: "action_menus", v: PROTOCOL_VERSION, disabled: false, repositories: {alpha: [item]}} as never)
        dashboard.runMenuItem("doctor-id")
        const run = sockets[0].sent.filter(m => m.type === "run_menu_item").at(-1) as {request_id: string}
        sockets[0].deliver({type: "action_rejected", v: PROTOCOL_VERSION, request_id: run.request_id, reason: "not allowed"})
        expect(dashboard.state.actionNotice).toBe("not allowed")
    })

    it("subscribes once connected and hands appends to the follower", () => {
        const {dashboard, sockets} = setup()
        dashboard.start()
        const onAppend = vi.fn()
        dashboard.follow(key, 120, "hidden", {onAppend})
        expect(sockets[0].sent).toEqual([])

        sockets[0].hello()
        expect(sockets[0].sent.filter(message => message.type === "subscribe")).toEqual([{type: "subscribe", v: PROTOCOL_VERSION, key, offset: 120, meta: "hidden"}])

        const chat = {available: false, code: "no_pane", message: "No pane"}
        const context = CONTEXT_SAMPLES.normal
        sockets[0].deliver({type: "append", v: PROTOCOL_VERSION, key, entries: [entry], offset: 200, chat, agent_state: "busy", context})
        const subagents = [{agent_id: "a1", agent_type: "Explore", description: "Find files", started_at: "2026-12-11T12:00:00Z", status: "running" as const}]
        sockets[0].deliver({type: "append", v: PROTOCOL_VERSION, key, entries: [], offset: 200, subagents})
        sockets[0].deliver({type: "append", v: PROTOCOL_VERSION, key, entries: [], offset: 200, subagents: []})
        const shells = [{task_id: "b1", call_id: "toolu_suite", kind: "background" as const, description: "Run the suite", command: "uv run pytest", started_at: "2026-12-11T12:00:00Z", status: "running" as const}]
        sockets[0].deliver({type: "append", v: PROTOCOL_VERSION, key, entries: [], offset: 200, shells})
        expect(onAppend.mock.calls).toEqual([
            [[entry], chat, "busy", context, undefined, undefined],
            [[], undefined, undefined, undefined, subagents, undefined],
            [[], undefined, undefined, undefined, [], undefined],
            [[], undefined, undefined, undefined, undefined, shells],
        ])
    })

    it("resubscribes from the latest offset after a reconnect", () => {
        const {dashboard, sockets} = setup()
        dashboard.start()
        sockets[0].hello()
        dashboard.follow(key, 120, "hidden", {onAppend: vi.fn()})
        sockets[0].deliver({type: "append", v: PROTOCOL_VERSION, key, entries: [entry], offset: 200})
        sockets[0].drop()
        sockets[0].sent = []
        sockets[0].hello()
        expect(sockets[0].sent.filter(message => message.type === "subscribe")).toEqual([{type: "subscribe", v: PROTOCOL_VERSION, key, offset: 200, meta: "hidden"}])
    })

    it("stops delivering after unfollow and tells the server", () => {
        const {dashboard, sockets} = setup()
        dashboard.start()
        sockets[0].hello()
        const onAppend = vi.fn()
        const unfollow = dashboard.follow(key, 0, "hidden", {onAppend})
        unfollow()
        expect(sockets[0].sent.at(-1)).toEqual({type: "unsubscribe", v: PROTOCOL_VERSION, key})
        sockets[0].deliver({type: "append", v: PROTOCOL_VERSION, key, entries: [entry], offset: 9})
        expect(onAppend).not.toHaveBeenCalled()
    })

    it("tells the follower when the server refuses the subscription", () => {
        const {dashboard, sockets} = setup()
        dashboard.start()
        sockets[0].hello()
        const onError = vi.fn()
        dashboard.follow(key, 0, "hidden", {onAppend: vi.fn(), onError})
        sockets[0].deliver({type: "subscribe_error", v: PROTOCOL_VERSION, key, message: "Unknown session"})
        expect(onError).toHaveBeenCalledWith("Unknown session")
    })

    it("keeps subagent and session subscriptions apart", () => {
        const {dashboard, sockets} = setup()
        dashboard.start()
        sockets[0].hello()
        const session = vi.fn()
        const subagent = vi.fn()
        const subKey = {...key, subagent_id: "a1"}
        dashboard.follow(key, 0, "hidden", {onAppend: session})
        dashboard.follow(subKey, 0, "hidden", {onAppend: subagent})
        sockets[0].deliver({type: "append", v: PROTOCOL_VERSION, key: subKey, entries: [entry], offset: 9})
        expect(subagent).toHaveBeenCalledOnce()
        expect(session).not.toHaveBeenCalled()
    })
})

describe('pending actions', () => {
    it('says a run that had not started when the connection dropped may need checking', () => {
        const {dashboard, sockets} = setup()
        dashboard.start()
        const socket = sockets[0]!
        socket.hello()
        dashboard.state.actionMenus = {box: [{id: 'restart', label: 'Restart', section: '', danger: false, target: 'box'}]}
        dashboard.runMenuItem('restart')
        const request = socket.sent.at(-1) as {request_id: string}
        socket.deliver({type: 'action_accepted', v: PROTOCOL_VERSION, request_id: request.request_id})
        socket.drop()
        expect(dashboard.state.pendingActions).toHaveLength(0)
        expect(dashboard.state.actionNotice).toMatch(/connection dropped before “Restart” started; check the queue/)
    })

    it('says nothing on a drop once the run has started', () => {
        const {dashboard, sockets} = setup()
        dashboard.start()
        const socket = sockets[0]!
        socket.hello()
        dashboard.state.actionMenus = {box: [{id: 'merge', label: 'Merge', section: '', danger: false, target: 'box'}]}
        dashboard.runMenuItem('merge')
        const request = socket.sent.at(-1) as {request_id: string}
        socket.deliver({type: 'action_started', v: PROTOCOL_VERSION, request_id: request.request_id, entry_id: 8})
        socket.drop()
        expect(dashboard.state.actionNotice).toBeNull()
    })

    it.each([false, true])('returns automatic questions to the background only on resolution (manual log: %s)', manual => {
        vi.useFakeTimers()
        const {dashboard, sockets} = setup()
        try {
            dashboard.start(); sockets[0]!.hello()
            const socket = sockets[0]!
            dashboard.state.actionMenus = {box: [{id: 'retarget', label: 'Retarget', section: '', danger: false, target: 'box'}]}
            dashboard.runMenuItem('retarget')
            const request = socket.sent.find(msg => msg.type === 'run_menu_item')
            expect(request).toMatchObject({item_id: 'retarget'})
            socket.deliver({type: 'action_started', v: PROTOCOL_VERSION, request_id: request!.request_id, entry_id: 8})
            vi.advanceTimersByTime(200)
            expect(dashboard.state.activeAction).toBeNull()
            expect(dashboard.state.pendingProgress).toBeNull()
            const entry = {entry_id: 8, argv: ['git', 'retarget', 'box'], target: 'box', origin: 'web', state: 'awaiting', finished: false}
            socket.deliver({type: 'action_state', v: PROTOCOL_VERSION, entries: [entry]})
            if (manual) dashboard.openToast(8)
            const question = {entry_id: 8, question_id: 1, prompt: {id: 1, kind: 'confirm' as const, question: 'Retarget?', options: []}, can_answer: true, reason: null, show_now: true}
            socket.deliver({type: 'action_questions', v: PROTOCOL_VERSION, questions: [question]})
            expect(dashboard.state.questionKeysGuarded).toBe(true)
            expect(dashboard.state.activeAction).toBe(8)
            dashboard.answerQuestion('answer', true)
            expect(dashboard.state.questionSending).toBe(true)
            socket.deliver({type: 'question_refused', v: PROTOCOL_VERSION, entry_id: 9, question_id: 1, reason: 'Unrelated refusal'})
            expect(dashboard.state.questionSending).toBe(true)
            socket.deliver({type: 'question_refused', v: PROTOCOL_VERSION, entry_id: 8, question_id: 1, reason: 'Invalid choice'})
            expect(dashboard.state.questionSending).toBe(false)
            expect(dashboard.state.activeQuestion).toMatchObject({question_id: 1, reason: 'Invalid choice'})
            socket.deliver({type: 'action_questions', v: PROTOCOL_VERSION, questions: [{...question, show_now: false}]})
            dashboard.answerQuestion('answer', true)
            socket.deliver({type: 'question_resolved', v: PROTOCOL_VERSION, entry_id: 8, question_id: 1, answered_by: null})
            expect(dashboard.state.activeQuestion).toBeNull()
            expect(dashboard.state.activeAction).toBe(manual ? 8 : null)
            socket.deliver({type: 'action_questions', v: PROTOCOL_VERSION, questions: [{...question, question_id: 2, prompt: {...question.prompt, id: 2, question: 'Push after retargeting?'}}]})
            expect(dashboard.state.activeQuestion?.question_id).toBe(2)
        } finally {
            dashboard.stop()
            vi.useRealTimers()
        }
    })

    it('returns a later bulk question to the background when action state precedes the acknowledgement', () => {
        const {dashboard, sockets} = setup()
        dashboard.start()
        const socket = sockets[0]!
        try {
            socket.hello()
            dashboard.runBulkAction('pull', ['one', 'two'])
            const request = socket.sent.find(msg => msg.type === 'run_bulk_action')!
            const one: ActionEntry = {entry_id: 7, batch_id: 99, batch_members: ['one'], argv: ['pull', 'one'], target: 'one', origin: 'web', transport: 'web', state: 'running', finished: false, request_id: null}
            const two = {...one, entry_id: 8, batch_members: ['two'], argv: ['pull', 'two'], target: 'two'}
            // Bulk action state has no request ID; the acknowledgement correlates all members.
            socket.deliver({type: 'action_state', v: PROTOCOL_VERSION, entries: [one]})
            socket.deliver({type: 'action_started', v: PROTOCOL_VERSION, request_id: request.request_id, entry_id: 7, entry_ids: [7, 8]})
            socket.deliver({type: 'action_state', v: PROTOCOL_VERSION, entries: [{...one, state: 'done', finished: true}, {...two, state: 'awaiting'}]})
            const question = {entry_id: 8, question_id: 1, prompt: {id: 1, kind: 'confirm' as const, question: 'Continue pulling two?', options: []}, can_answer: true, reason: null, show_now: true}
            socket.deliver({type: 'action_questions', v: PROTOCOL_VERSION, questions: [question]})
            expect(dashboard.state.activeQuestion).toEqual(question)
            expect(dashboard.state.activeAction).toBe(8)
            dashboard.answerQuestion('answer', true)
            expect(socket.sent.at(-1)).toMatchObject({type: 'answer_question', entry_id: 8, question_id: 1, disposition: 'answer', value: true})
            socket.deliver({type: 'question_resolved', v: PROTOCOL_VERSION, entry_id: 8, question_id: 1, answered_by: 'web'})
            expect(dashboard.state.activeQuestion).toBeNull()
            expect(dashboard.state.activeAction).toBeNull()
        } finally {
            dashboard.stop()
        }
    })

    it('leaves a background question in the queue when another log is open', () => {
        const {dashboard, sockets} = setup()
        dashboard.start()
        const socket = sockets[0]!
        socket.hello()
        socket.deliver({type: 'action_menus', v: PROTOCOL_VERSION, disabled: false, containers: {box: [{id: 'refresh', label: 'Refresh', section: '', danger: false, target: 'box'}]}})
        dashboard.runMenuItem('refresh')
        const request = socket.sent.find(msg => msg.type === 'run_menu_item')!
        socket.deliver({type: 'action_started', v: PROTOCOL_VERSION, request_id: request.request_id, entry_id: 8})
        const entry = {entry_id: 8, argv: ['fetch'], target: 'box', origin: 'web', state: 'awaiting', finished: false}
        socket.deliver({type: 'action_state', v: PROTOCOL_VERSION, entries: [entry, {...entry, entry_id: 9, state: 'running'}]})
        dashboard.openToast(9)
        const question = {entry_id: 8, question_id: 1, prompt: {id: 1, kind: 'confirm' as const, question: 'Continue?', options: []}, can_answer: true, reason: null, show_now: true}
        socket.deliver({type: 'action_questions', v: PROTOCOL_VERSION, questions: [question]})
        expect(dashboard.state.activeAction).toBe(9)
        expect(dashboard.state.activeQuestion).toBeNull()
        expect(dashboard.state.commandQuestions).toEqual([question])
        dashboard.stop()
    })

    it('shows the card merge after its real INTO picker is answered, including on another browser', () => {
        const {dashboard, sockets} = setup()
        dashboard.start(); const socket = sockets[0]!; socket.hello()
        dashboard.state.view = snapshotOf([repoGroup('alpha', container('alpha-one'), container('alpha-two'))]).view
        const entry = {entry_id: 19, argv: ['merge', 'alpha-one'], target: 'alpha-one', origin: 'web', state: 'awaiting', finished: false}
        socket.deliver({type: 'action_state', v: PROTOCOL_VERSION, entries: [entry]})
        socket.deliver({type: 'action_questions', v: PROTOCOL_VERSION, questions: [{entry_id: 19, question_id: 1, can_answer: true, reason: null, show_now: true, prompt: {id: 1, kind: 'choose_many', question: 'Select containers to merge INTO (each takes every source):', options: [{id: '0', title: 'two', label: 'two'}]}}]})
        dashboard.answerQuestion('answer', ['0'])
        socket.deliver({type: 'question_resolved', v: PROTOCOL_VERSION, entry_id: 19, question_id: 1, answered_by: 'web'})
        // Metadata belongs to the shared entry, not to the browser that answered.
        const running = {...entry, state: 'running', merge_targets: ['two']}
        socket.deliver({type: 'action_state', v: PROTOCOL_VERSION, entries: [running]})
        expect(busyContainer(dashboard.state, 'alpha-one')).toBe('Merging into two…')
        const other = setup(); other.dashboard.start(); other.sockets[0]!.hello()
        other.dashboard.state.view = dashboard.state.view
        other.sockets[0]!.deliver({type: 'action_state', v: PROTOCOL_VERSION, entries: [running]})
        expect(busyContainer(other.dashboard.state, 'alpha-one')).toBe('Merging into two…')
    })

    it.each(['done', 'failed'])('shows a confirmed merge until it finishes (%s)', state => {
        const {dashboard, sockets} = setup()
        dashboard.start(); const socket = sockets[0]!; socket.hello()
        dashboard.state.actionMenus = {box: [{id: 'merge', label: 'Merge', section: '', danger: false, target: 'box'}]}
        dashboard.state.view = snapshotOf([repoGroup('alpha', container('box'))]).view
        dashboard.runMenuItem('merge')
        const request = socket.sent.at(-1)!
        if (request.type !== 'run_menu_item') throw new Error('wrong request')
        socket.deliver({type: 'action_accepted', v: PROTOCOL_VERSION, request_id: request.request_id})
        socket.deliver({type: 'action_started', v: PROTOCOL_VERSION, request_id: request.request_id, entry_id: 9})
        const entry = {entry_id: 9, argv: ['git', 'merge', 'box', '--into', 'target', '--confirm'], target: 'box', origin: 'web', state: 'awaiting', finished: false}
        socket.deliver({type: 'action_state', v: PROTOCOL_VERSION, entries: [entry]})
        socket.deliver({type: 'action_questions', v: PROTOCOL_VERSION, questions: [{entry_id: 9, question_id: 1, can_answer: true, reason: null, show_now: true, prompt: {id: 1, kind: 'confirm', question: 'Merge box into target?', options: []}}]})
        expect(busyContainer(dashboard.state, 'box')).toBeNull()
        dashboard.answerQuestion('answer', true)
        socket.deliver({type: 'question_resolved', v: PROTOCOL_VERSION, entry_id: 9, question_id: 1, answered_by: 'web'})
        socket.deliver({type: 'action_state', v: PROTOCOL_VERSION, entries: [{...entry, state: 'running'}]})
        expect(busyContainer(dashboard.state, 'box')).toBe('Merging into target…')
        socket.deliver({type: 'action_state', v: PROTOCOL_VERSION, entries: [{...entry, state, finished: true}]})
        expect(busyContainer(dashboard.state, 'box')).toBeNull()
    })

    it('derives merge sources within the repository, clears on finish and authoritative replay', () => {
        const {dashboard, sockets} = setup()
        dashboard.start(); const socket = sockets[0]!; socket.hello()
        dashboard.state.view = snapshotOf([repoGroup('beta', container('beta-one', 'beta')), repoGroup('alpha', container('alpha-one'), container('alpha-three'))]).view
        const entry = {entry_id: 9, argv: ['merge', 'one', 'three', '--into', 'two'], target: 'alpha-one, alpha-three', origin: 'web', state: 'running', finished: false}
        socket.deliver({type: 'action_state', v: PROTOCOL_VERSION, entries: [entry]})
        expect(busyContainer(dashboard.state, 'alpha-one')).toBe('Merging into two…')
        expect(busyContainer(dashboard.state, 'alpha-three')).toBe('Merging into two…')
        expect(busyContainer(dashboard.state, 'beta-one')).toBeNull()
        socket.drop(); socket.hello()
        expect(busyContainer(dashboard.state, 'alpha-one')).toBe('Merging into two…')
        socket.deliver({type: 'action_state', v: PROTOCOL_VERSION, entries: []})
        expect(busyContainer(dashboard.state, 'alpha-one')).toBeNull()
    })

    it('shows busy only while a non-question action is pending or running', () => {
        const {dashboard, sockets} = setup()
        dashboard.start(); const socket = sockets[0]!; socket.hello()
        dashboard.state.actionMenus = {box: [{id: 'restart', label: 'Restart', section: '', danger: false, target: 'box'}]}
        dashboard.runMenuItem('restart')
        expect(busyContainer(dashboard.state, 'box')).toBe('Restart')
        const request = socket.sent.at(-1)!
        if (request.type !== 'run_menu_item') throw new Error('wrong request')
        socket.deliver({type: 'action_rejected', v: PROTOCOL_VERSION, request_id: request.request_id, reason: 'Denied'})
        expect(busyContainer(dashboard.state, 'box')).toBeNull()
        dashboard.state.actionEntries = [{entry_id: 3, argv: ['restart'], target: 'box', origin: 'web', state: 'running', finished: false}]
        expect(busyContainer(dashboard.state, 'box')).toBe('restart')
        dashboard.state.actionEntries[0]!.state = 'awaiting'
        expect(busyContainer(dashboard.state, 'box')).toBeNull()
        dashboard.state.actionEntries[0]!.state = 'cancelled'
        dashboard.state.actionEntries[0]!.finished = true
        expect(busyContainer(dashboard.state, 'box')).toBeNull()
    })


})

describe("Dashboard user-initiated sends", () => {
    const question = {entry_id: 4, question_id: 1, can_answer: true, reason: null, show_now: true,
        prompt: {id: 1, kind: "confirm", question: "Merge?", options: [], context: {}}} as const

    function connected() {
        const {dashboard, sockets} = setup()
        dashboard.start()
        sockets[0].hello()
        return {dashboard, socket: sockets[0]}
    }

    it('does not wait forever for a tracked mount that was only acknowledged', async () => {
        vi.useFakeTimers()
        const {dashboard, socket} = connected()
        try {
            const result = dashboard.runMenuItemTracked('mount-data', {label: 'Mount data', target: 'box'})
            const request = socket.sent.at(-1)!
            if (request.type !== 'run_menu_item') throw new Error('wrong request')
            socket.deliver({type: 'action_accepted', v: PROTOCOL_VERSION, request_id: request.request_id})
            const settled = vi.fn()
            void result.then(settled)
            await vi.advanceTimersByTimeAsync(7_000)
            expect(settled).toHaveBeenCalledWith({reason: 'The action may still be running. Check its status before trying again.'})
        } finally {
            dashboard.stop()
            vi.useRealTimers()
        }
    })

    it("closes Cancel immediately, sends it and shows a refusal", () => {
        const {dashboard, socket} = connected()
        dashboard.openQuestion({...question, prompt: {...question.prompt, options: []}})
        dashboard.answerQuestion("cancel")
        expect(dashboard.state.activeQuestion).toBeNull()
        expect(socket.sent.at(-1)).toMatchObject({type: 'answer_question', disposition: 'cancel'})
        socket.deliver({type: 'action_questions', v: PROTOCOL_VERSION, questions: [{...question, prompt: {...question.prompt, options: []}}]})
        expect(dashboard.state.activeQuestion).toBeNull()
        socket.deliver({type: 'question_refused', v: PROTOCOL_VERSION, entry_id: 4, question_id: 1, reason: 'Denied'})
        expect(dashboard.state.toasts).toEqual(expect.arrayContaining([expect.objectContaining({kind: 'failed', label: 'Denied'})]))
    })

    it("refuses an answer the socket would drop, visibly, without leaving the dialog pending", () => {
        const {dashboard, socket} = connected()
        dashboard.openQuestion({...question, prompt: {...question.prompt, options: []}})
        socket.accepting = false
        dashboard.answerQuestion("answer", true)
        expect(dashboard.state.questionSending).toBe(false)
        expect(dashboard.state.activeQuestion).not.toBeNull()
        expect(dashboard.state.actionNotice).toMatch(/not connected/i)
    })

    it("refuses a menu action, a bulk action and a dismissal the socket would drop", () => {
        const {dashboard, socket} = connected()
        socket.accepting = false
        dashboard.runMenuItem("destroy:feat-x")
        expect(dashboard.state.actionNotice).toMatch(/not connected/i)
        dashboard.state.actionNotice = null
        dashboard.runBulkAction("stop", ["a", "b"])
        expect(dashboard.state.actionNotice).toMatch(/not connected/i)
        dashboard.state.actionNotice = null
        dashboard.dismissActions(3)
        expect(dashboard.state.actionNotice).toMatch(/not connected/i)
    })

    it("sends a merge with its sources and targets, and no browser confirmation", () => {
        const {dashboard, socket} = connected()
        dashboard.runMerge(["a-two"], ["a-one", "a-three"])
        expect(socket.sent.at(-1)).toMatchObject({type: "run_merge", sources: ["a-two"], targets: ["a-one", "a-three"]})
        expect(dashboard.state.destroyConfirmation).toBeNull()
        socket.accepting = false
        dashboard.runMerge(["a-two"], ["a-one"])
        expect(dashboard.state.actionNotice).toMatch(/not connected/i)
    })

    it("sends normally when connected, with no notice", () => {
        const {dashboard, socket} = connected()
        dashboard.runMenuItem("destroy:feat-x")
        expect(socket.sent.at(-1)).toMatchObject({type: "run_menu_item", item_id: "destroy:feat-x"})
        dashboard.openQuestion({...question, prompt: {...question.prompt, options: []}})
        dashboard.answerQuestion("answer", true)
        expect(dashboard.state.questionSending).toBe(true)
        expect(dashboard.state.actionNotice).toBeNull()
    })

    it("releases a pending answer when the connection drops, so it can be answered again", () => {
        const {dashboard, socket} = connected()
        dashboard.openQuestion({...question, prompt: {...question.prompt, options: []}})
        dashboard.answerQuestion("answer", true)
        expect(dashboard.state.questionSending).toBe(true)
        socket.drop()
        socket.hello()
        expect(dashboard.state.questionSending).toBe(false)
    })
})

describe("Dashboard agent session requests", () => {
    function connected() {
        const {dashboard, sockets} = setup()
        dashboard.start()
        sockets[0].hello()
        return {dashboard, socket: sockets[0]}
    }
    const requestId = (socket: FakeSocket) => (socket.sent.at(-1) as {request_id: string}).request_id
    /** The reply if it has settled, else "pending": a missing settlement fails by assertion, not by hanging. */
    const settled = <T>(promise: Promise<T>) => Promise.race([promise, Promise.resolve("pending" as const)])

    it("settles with a refusal when the connection drops before the reply", async () => {
        const {dashboard, socket} = connected()
        const reply = dashboard.openAgentSession("alpha-1", null, null)
        socket.drop()
        expect(await settled(reply)).toEqual({reason: expect.stringMatching(/connection/i)})
    })

    it("settles with a refusal when no reply arrives in time, and ignores a late reply", async () => {
        vi.useFakeTimers()
        try {
            const {dashboard, socket} = connected()
            const reply = dashboard.openAgentSession("alpha-1", null, null)
            const id = requestId(socket)
            await vi.advanceTimersByTimeAsync(5_999)
            expect(await settled(reply)).toBe("pending")
            await vi.advanceTimersByTimeAsync(1)
            expect(await settled(reply)).toEqual({reason: expect.stringMatching(/timed out/i)})
            // A late refusal belongs to the page that sent the request, never the global notice.
            socket.deliver({type: "action_rejected", v: PROTOCOL_VERSION, request_id: id, reason: "not allowed"})
            expect(dashboard.state.actionNotice).toBeNull()
        } finally {
            vi.useRealTimers()
        }
    })

    it('retains accepted container progress on reconnect until authoritative replay', () => {
        const {dashboard, socket} = connected()
        dashboard.state.pendingActions = [{requestId: 'r1', entryId: 7, accepted: true, label: 'Updating PR…', target: 'alpha-1'}]
        socket.drop()
        expect(dashboard.state.pendingActions.map(p => p.label)).toEqual(['Updating PR…'])
        socket.hello()
        socket.deliver({type: 'action_state', v: PROTOCOL_VERSION, entries: [{entry_id: 7, request_id: 'r1', argv: ['pr', 'update'], target: 'alpha-1', origin: 'web', state: 'running', finished: false}]})
        expect(dashboard.state.pendingActions).toHaveLength(0)
        expect(dashboard.state.actionEntries[0]?.argv).toEqual(['pr', 'update'])
        dashboard.stop()
    })

    it("keeps restart pending after acceptance until its run starts", async () => {
        vi.useFakeTimers()
        try {
            const {dashboard, socket} = connected()
            const timers = vi.spyOn(globalThis, 'setTimeout')
            const reply = dashboard.restartAgentSession('alpha-1', 's-1')
            expect(timers.mock.calls.some(([, delay]) => delay === 6_000)).toBe(false)
            const id = requestId(socket)
            socket.deliver({type: 'action_accepted', v: PROTOCOL_VERSION, request_id: id})
            expect(dashboard.state.pendingActions[0]?.accepted).toBe(true)
            await vi.advanceTimersByTimeAsync(7_000)
            expect(await settled(reply)).toBe('pending')
            socket.deliver({type: 'action_started', v: PROTOCOL_VERSION, request_id: id, entry_id: 9})
            expect(await settled(reply)).toEqual({entryId: 9})
        } finally { vi.useRealTimers() }
    })

    it('uses distinct restart request ids across tabs sharing a device', async () => {
        const first = connected(), second = connected()
        const one = first.dashboard.restartAgentSession('alpha-1', 's-1')
        const two = second.dashboard.restartAgentSession('alpha-1', 's-1')
        expect(requestId(first.socket)).not.toBe(requestId(second.socket))
        first.socket.drop(); second.socket.drop()
        expect(await settled(one)).toHaveProperty('reason')
        expect(await settled(two)).toHaveProperty('reason')
        first.dashboard.stop(); second.dashboard.stop()
    })

    it('recovers an accepted restart from replay after its connection drops', async () => {
        const {dashboard, socket} = connected()
        const reply = dashboard.restartAgentSession('alpha-1', 's-1')
        const id = requestId(socket)
        socket.deliver({type: 'action_accepted', v: PROTOCOL_VERSION, request_id: id})
        socket.drop()
        expect(await settled(reply)).toBe('pending')
        socket.hello()
        const competing = {entry_id: 18, request_id: 'other-tab-request', argv: ['agent', 'restart', 'alpha-1', 's-1'], target: 'alpha-1', origin: 'boox', state: 'done', finished: true, status: 0}
        socket.deliver({type: 'action_state', v: PROTOCOL_VERSION, entries: [competing]})
        expect(await settled(reply)).toBe('pending')
        socket.deliver({type: 'action_state', v: PROTOCOL_VERSION, entries: [competing, {...competing, entry_id: 19, request_id: id}]})
        expect(await settled(reply)).toEqual({entryId: 19})
        dashboard.stop()
    })

    it("reports a slow orchestration edit as still running, not refused, and still resolves a late reply", async () => {
        vi.useFakeTimers()
        try {
            const {dashboard, socket} = connected()
            let slow = 0
            const reply = dashboard.editOrchestration("alpha-orch", {kind: "loose", on: true}, () => { slow++ })
            const id = requestId(socket)
            await vi.advanceTimersByTimeAsync(5_999)
            expect(slow).toBe(0)
            await vi.advanceTimersByTimeAsync(1)
            expect(slow).toBe(1)
            expect(await settled(reply)).toBe("pending")
            await vi.advanceTimersByTimeAsync(60_000)
            expect(await settled(reply)).toBe("pending")
            socket.deliver({type: "action_started", v: PROTOCOL_VERSION, request_id: id, entry_id: 9})
            expect(await settled(reply)).toEqual({entryId: 9})
            // a late refusal reaches the caller too, never the global notice
            const refused = dashboard.editOrchestration("alpha-orch", {kind: "loose", on: false}, () => {})
            const second = requestId(socket)
            await vi.advanceTimersByTimeAsync(6_000)
            socket.deliver({type: "action_rejected", v: PROTOCOL_VERSION, request_id: second, reason: "A grant change for 'alpha-orch' is still running"})
            expect(await settled(refused)).toEqual({reason: expect.stringMatching(/still running/)})
            expect(dashboard.state.actionNotice).toBeNull()
        } finally {
            vi.useRealTimers()
        }
    })

    it("still refuses a slow orchestration edit on a disconnect, and an edit without onSlow keeps the timeout refusal", async () => {
        vi.useFakeTimers()
        try {
            const {dashboard, socket} = connected()
            const slowEdit = dashboard.editOrchestration("alpha-orch", {kind: "loose", on: true}, () => {})
            await vi.advanceTimersByTimeAsync(6_000)
            socket.drop()
            expect(await settled(slowEdit)).toEqual({reason: expect.stringMatching(/connection/i)})
        } finally {
            vi.useRealTimers()
        }
        vi.useFakeTimers()
        try {
            const {dashboard} = connected()
            const plain = dashboard.editOrchestration("alpha-orch", {kind: "loose", on: true})
            await vi.advanceTimersByTimeAsync(6_000)
            expect(await settled(plain)).toEqual({reason: expect.stringMatching(/timed out/i)})
        } finally {
            vi.useRealTimers()
        }
    })

    it("answers a refusal to the caller only, not as the global action notice", async () => {
        const {dashboard, socket} = connected()
        const reply = dashboard.openAgentSession("alpha-1", null, null)
        socket.deliver({type: "action_rejected", v: PROTOCOL_VERSION, request_id: requestId(socket), reason: "not allowed"})
        expect(await settled(reply)).toEqual({reason: "not allowed"})
        expect(dashboard.state.actionNotice).toBeNull()
    })

    it("closes a session with a close_agent_session request answered like the others", async () => {
        const {dashboard, socket} = connected()
        const reply = dashboard.closeAgentSession("alpha-1", "s-1")
        expect(socket.sent.at(-1)).toMatchObject({type: "close_agent_session", container: "alpha-1", session_id: "s-1"})
        socket.deliver({type: "action_started", v: PROTOCOL_VERSION, request_id: requestId(socket), entry_id: 7})
        expect(await settled(reply)).toEqual({entryId: 7})
        const refused = dashboard.closeAgentSession("alpha-1", "s-2")
        socket.deliver({type: "action_rejected", v: PROTOCOL_VERSION, request_id: requestId(socket), reason: "not allowed"})
        expect(await settled(refused)).toEqual({reason: "not allowed"})
        expect(dashboard.state.actionNotice).toBeNull()
    })

    it("answers a send the socket refuses to the caller only", async () => {
        const {dashboard, socket} = connected()
        socket.accepting = false
        expect(await dashboard.openAgentSession("alpha-1", null, null)).toEqual({reason: expect.stringMatching(/not connected/i)})
        expect(dashboard.state.actionNotice).toBeNull()
    })
})

describe('Recent use visits', () => {
    it('sends a visit, and keeps the latest one made while disconnected until the connection is back', () => {
        const {dashboard, sockets} = setup()
        dashboard.start()
        dashboard.visit('alpha', 'alpha-one')
        dashboard.visit('beta')
        expect(sockets[0].sent).toEqual([])
        sockets[0].hello()
        expect(sockets[0].sent.filter(m => m.type === 'visit')).toEqual([{type: 'visit', v: PROTOCOL_VERSION, prefix: 'beta', container: null}])
        dashboard.visit('alpha', 'alpha-two')
        expect(sockets[0].sent.at(-1)).toEqual({type: 'visit', v: PROTOCOL_VERSION, prefix: 'alpha', container: 'alpha-two'})
        sockets[0].drop()
        sockets[0].hello()
        expect(sockets[0].sent.filter(m => m.type === 'visit')).toHaveLength(2)
    })
})

describe('Context container menus', () => {
    it('sends context changes and retains context across reconnect', () => {
        const {dashboard, sockets} = setup()
        dashboard.start()
        sockets[0].hello()
        dashboard.setMenuContext('alpha-one')
        expect(sockets[0].sent.at(-1)).toMatchObject({type: 'get_action_menus', context_container: 'alpha-one'})
        dashboard.setMenuContext(null)
        expect(sockets[0].sent.at(-1)).toMatchObject({type: 'get_action_menus', context_container: null})
    })

    it('never asks for menus on a front page: the server pushes them when they change', () => {
        vi.stubGlobal("fetch", vi.fn(() => new Promise<Response>(() => {})))
        const {dashboard, sockets} = setup()
        dashboard.start()
        sockets[0].hello()
        sockets[0].sent.length = 0
        for (const seq of [1, 2, 3]) {
            sockets[0].deliver({type: "front_page", v: PROTOCOL_VERSION, view: {repos: [], updated_at: null, seq} as never})
        }
        expect(sockets[0].sent.map(m => m.type)).not.toContain('get_action_menus')
        dashboard.stop()
    })
})

describe("Dashboard screen lock messages", () => {
    function connected() {
        vi.stubGlobal("fetch", vi.fn(() => new Promise<Response>(() => {})))
        const {dashboard, sockets} = setup()
        dashboard.start()
        sockets[0].hello()
        return {dashboard, socket: sockets[0]}
    }

    it("clears what the server sent on locked, keeps the socket and tells the app", () => {
        const {dashboard, socket} = connected()
        socket.deliver({type: "front_page", v: PROTOCOL_VERSION, view: {repos: [], updated_at: null} as never})
        const locks: (boolean | null)[] = []
        dashboard.onLockChange((locked) => locks.push(locked))
        const stopped = vi.spyOn(socket, "stop")

        socket.deliver({type: "locked", v: PROTOCOL_VERSION})

        expect(dashboard.state.view).toBeNull()
        expect(dashboard.state.connected).toBe(true)
        expect(dashboard.state.device).toBe("boox")
        expect(stopped).not.toHaveBeenCalled()
        expect(locks).toEqual([true])
    })

    it("asks for its data again on unlocked, on the same connection", () => {
        const {dashboard, socket} = connected()
        const unfollow = dashboard.follow(key, 7, "hidden", {onAppend: () => {}} as never)
        socket.deliver({type: "locked", v: PROTOCOL_VERSION})
        socket.sent.length = 0
        const locks: (boolean | null)[] = []
        dashboard.onLockChange((locked) => locks.push(locked))

        socket.deliver({type: "unlocked", v: PROTOCOL_VERSION})

        const types = socket.sent.map((m) => m.type)
        expect(types).toContain("get_card_settings")
        expect(types).toContain("get_action_menus")
        expect(types).toContain("subscribe")
        expect(locks).toEqual([false])
        unfollow()
    })

    it("asks for nothing on a connection made while the lock screen shows", () => {
        const fetchMock = vi.fn(() => new Promise<Response>(() => {}))
        vi.stubGlobal("fetch", fetchMock)
        const {dashboard, sockets} = setup()
        dashboard.hold(true)
        dashboard.start()

        sockets[0].hello()

        expect(sockets[0].sent).toEqual([])
        expect(fetchMock).not.toHaveBeenCalled()
        sockets[0].deliver({type: "unlocked", v: PROTOCOL_VERSION})
        expect(sockets[0].sent.map((m) => m.type)).toContain("get_card_settings")
    })

    it("keeps what it shows on an unlocked that no locked came before (#289)", () => {
        const {dashboard, socket} = connected()
        socket.deliver({type: "front_page", v: PROTOCOL_VERSION, view: {repos: [], updated_at: null} as never})
        socket.sent.length = 0

        socket.deliver({type: "unlocked", v: PROTOCOL_VERSION})

        expect(dashboard.state.view).not.toBeNull()
        expect(socket.sent.map((m) => m.type)).toContain("get_card_settings")
    })

    it("asks for the lock on a connection made at the lock screen, and for its data once let go (#289)", () => {
        vi.stubGlobal("fetch", vi.fn(() => new Promise<Response>(() => {})))
        const {dashboard, sockets} = setup()
        const locks: (boolean | null)[] = []
        dashboard.onLockChange((locked) => locks.push(locked))
        dashboard.hold(true)
        dashboard.start()

        sockets[0].hello()
        expect(locks).toEqual([null])
        // Unlocked before it connected: the server sends its data at once, and no `unlocked`.
        const notice = {key: "wait"} as never
        sockets[0].deliver({type: "notifications", v: PROTOCOL_VERSION, entries: [notice]})
        expect(sockets[0].sent).toEqual([])
        dashboard.hold(false)

        expect(sockets[0].sent.filter((m) => m.type === "get_card_settings")).toHaveLength(1)
        expect(dashboard.state.notifications).toEqual([notice])
        dashboard.hold(false)
        expect(sockets[0].sent.filter((m) => m.type === "get_card_settings")).toHaveLength(1)
    })
})

it("retries a transient details error when the view is reopened", () => {
    const {dashboard, sockets} = setup()
    dashboard.start()
    const socket = sockets[0]!
    socket.hello()
    const close = dashboard.containerDetails('alpha', () => {})
    const requests = () => socket.sent.filter(m => m.type === 'container_details')
    socket.deliver({type: 'container_details_error', v: PROTOCOL_VERSION, request_id: requests()[0]!.request_id, message: 'temporary'})
    close()
    const receive = vi.fn()
    dashboard.containerDetails('alpha', receive)
    expect(requests()).toHaveLength(2)
    expect(requests()[1]!.request_id).not.toBe(requests()[0]!.request_id)
    dashboard.stop()
})

it("publishes successful details despite continuous snapshot changes and coalesces refresh", () => {
    const {dashboard, sockets} = setup(); dashboard.start()
    const socket = sockets[0]!; socket.hello()
    const row = {name: 'alpha', short_name: 'alpha', agent: null, state: 'Running', phase: null, cells: [], depth: 0, orchestrator: false, child_count: 0, child: null}
    const page = (state: string) => ({seq: 1, gathered_at: '', stale: false, stale_reason: null, columns: [], repos: [{prefix: 'alpha', containers: [{...row, state}]}]})
    socket.deliver({type: 'front_page', v: PROTOCOL_VERSION, view: page('Running')})
    const first = vi.fn(), second = vi.fn()
    const close = dashboard.containerDetails('alpha', first)
    dashboard.containerDetails('alpha', second)
    const requests = () => socket.sent.filter(m => m.type === 'container_details')
    close()
    socket.deliver({type: 'front_page', v: PROTOCOL_VERSION, view: page('Stopped')})
    socket.deliver({type: 'front_page', v: PROTOCOL_VERSION, view: page('Starting')})
    const details = {name: 'alpha', card: {sessions: [], cpu: {percent: null, limit_cores: null, load_level: 'ok' as const}, memory: {used_bytes: null, limit_bytes: null, load_level: 'ok' as const}, git: {ahead: null, behind: null}}, history: [], uptime_seconds: null, base_image: null, mode: 'clone'}
    socket.deliver({type: 'container_details', v: PROTOCOL_VERSION, request_id: requests()[0]!.request_id, details})
    expect(first).not.toHaveBeenCalled()
    expect(second).toHaveBeenLastCalledWith(details, undefined)
    expect(requests()).toHaveLength(2)
    socket.deliver({type: 'front_page', v: PROTOCOL_VERSION, view: page('Running')})
    socket.deliver({type: 'container_details', v: PROTOCOL_VERSION, request_id: requests()[1]!.request_id, details})
    expect(second).toHaveBeenCalledTimes(2)
    expect(requests()).toHaveLength(3)
    dashboard.stop()
})

it("shares concurrent container details requests", () => {
    const {dashboard, sockets} = setup()
    dashboard.start()
    const socket = sockets[0]!
    socket.hello()
    const first = vi.fn(), second = vi.fn()
    dashboard.containerDetails("alpha", first)
    dashboard.containerDetails("alpha", second)
    const requests = socket.sent.filter(m => m.type === "container_details")
    expect(requests).toHaveLength(1)
    socket.deliver({type: "container_details_error", v: PROTOCOL_VERSION, request_id: requests[0]!.request_id, message: "not found"})
    expect(first).toHaveBeenCalledWith(null, "not found")
    expect(second).toHaveBeenCalledWith(null, "not found")
    dashboard.stop()
})

it("refreshes details on container changes but not age ticks", () => {
    const {dashboard, sockets} = setup()
    dashboard.start()
    const socket = sockets[0]!
    socket.hello()
    const page = (state: string, age: number) => ({seq: 1, gathered_at: "2026-01-01", stale: false, stale_reason: null, columns: [], repos: [{prefix: "alpha", containers: [{name: "alpha", short_name: "alpha", agent: null, state, phase: null, cells: [`${age}s`], depth: 0, orchestrator: false, child_count: 0, child: null}]}]})
    socket.deliver({type: "front_page", v: PROTOCOL_VERSION, view: page("Running", 1)})
    dashboard.containerDetails("alpha", vi.fn())
    const requests = () => socket.sent.filter(m => m.type === "container_details")
    const first = requests()[0]!
    socket.deliver({type: "container_details_error", v: PROTOCOL_VERSION, request_id: first.request_id, message: "unavailable"})
    socket.deliver({type: "front_page", v: PROTOCOL_VERSION, view: page("Running", 2)})
    expect(requests()).toHaveLength(1)
    socket.deliver({type: "front_page", v: PROTOCOL_VERSION, view: page("Stopped", 2)})
    expect(requests()).toHaveLength(2)
    dashboard.stop()
})

it("matches details replies to their request", () => {
    const {dashboard, sockets} = setup()
    dashboard.start()
    const socket = sockets[0]!
    socket.hello()
    const first = vi.fn(), second = vi.fn()
    dashboard.containerDetails("alpha", first)
    dashboard.containerDetails("beta", second)
    const requests = socket.sent.filter(m => m.type === "container_details")
    socket.deliver({type: "container_details_error", v: PROTOCOL_VERSION, request_id: requests[1]!.request_id, message: "beta error"})
    expect(first).not.toHaveBeenCalled()
    expect(second).toHaveBeenCalledWith(null, "beta error")
    socket.deliver({type: "container_details_error", v: PROTOCOL_VERSION, request_id: requests[0]!.request_id, message: "alpha error"})
    expect(first).toHaveBeenCalledWith(null, "alpha error")
    dashboard.stop()
})

it("clears cached details when a container disappears from scope", () => {
    const {dashboard, sockets} = setup()
    dashboard.start(); const socket = sockets[0]!; socket.hello()
    const row = {name: "alpha", short_name: "alpha", agent: null, state: "Running", phase: null, cells: [], depth: 0, orchestrator: false, child_count: 0, child: null}
    const view = {seq: 1, gathered_at: "", stale: false, stale_reason: null, columns: [], repos: [{prefix: "alpha", containers: [row]}]}
    socket.deliver({type: "front_page", v: PROTOCOL_VERSION, view})
    const receive = vi.fn()
    dashboard.containerDetails("alpha", receive)
    const req = socket.sent.filter(m => m.type === "container_details")[0]!
    const details = {name: "alpha", card: {sessions: [], cpu: {percent: null, limit_cores: null, load_level: "ok" as const}, memory: {used_bytes: null, limit_bytes: null, load_level: "ok" as const}, git: {ahead: null, behind: null}}, history: [], uptime_seconds: null, base_image: "secret", mode: "clone"}
    socket.deliver({type: "container_details", v: PROTOCOL_VERSION, request_id: req.request_id, details})
    socket.deliver({type: "front_page", v: PROTOCOL_VERSION, view: {...view, repos: []}})
    expect(receive).toHaveBeenLastCalledWith(null, "Container not found")
    const other = vi.fn(); dashboard.containerDetails("alpha", other)
    expect(other).not.toHaveBeenCalledWith(details, undefined)
    dashboard.stop()
})

it("reports disconnect to existing details subscribers", () => {
    const {dashboard, sockets} = setup(); dashboard.start()
    const socket = sockets[0]!; socket.hello()
    const receive = vi.fn(); dashboard.containerDetails("alpha", receive)
    socket.drop()
    expect(receive).toHaveBeenLastCalledWith(null, "Details unavailable while disconnected")
    dashboard.stop()
})

it("fetches open details again after a reconnect", () => {
    const {dashboard, sockets} = setup()
    dashboard.start(); const socket = sockets[0]!; socket.hello()
    const receive = vi.fn()
    dashboard.containerDetails("alpha", receive)
    const requests = () => socket.sent.filter(m => m.type === "container_details")
    const details = {name: 'alpha', card: {sessions: [], cpu: {percent: null, limit_cores: null, load_level: 'ok' as const}, memory: {used_bytes: null, limit_bytes: null, load_level: 'ok' as const}, git: {ahead: null, behind: null}}, history: [], uptime_seconds: null, base_image: null, mode: 'clone'}
    socket.deliver({type: "container_details", v: PROTOCOL_VERSION, request_id: requests()[0]!.request_id, details})
    socket.drop()
    socket.hello()
    expect(requests()).toHaveLength(2)
    socket.deliver({type: "container_details", v: PROTOCOL_VERSION, request_id: requests()[1]!.request_id, details})
    expect(receive).toHaveBeenLastCalledWith(details, undefined)
    dashboard.stop()
})

describe("details change key", () => {
    const card = (percent: number, samples: number) => ({sessions: [], cpu: {percent, limit_cores: null, load_level: 'ok' as const}, memory: {used_bytes: percent * 1000, limit_bytes: null, load_level: 'ok' as const}, git: {ahead: null, behind: null},
        history: Array.from({length: samples}, (_, i) => ({at: `2026-01-01T00:00:0${i}Z`, cpu_percent: percent, memory_bytes: null}))})
    const page = (percent: number, samples: number, state = 'Running') => ({seq: 1, gathered_at: '', stale: false, stale_reason: null, columns: [], repos: [{prefix: 'alpha', containers: [{name: 'alpha', short_name: 'alpha', agent: null, state, phase: null, cells: [], depth: 0, orchestrator: false, child_count: 0, child: null, card: card(percent, samples)}]}]})

    it("does not refetch details for live resource samples alone", () => {
        const {dashboard, sockets} = setup(); dashboard.start(); const socket = sockets[0]!; socket.hello()
        socket.deliver({type: 'front_page', v: PROTOCOL_VERSION, view: page(10, 1)})
        dashboard.containerDetails('alpha', vi.fn())
        const requests = () => socket.sent.filter(m => m.type === 'container_details')
        socket.deliver({type: 'container_details_error', v: PROTOCOL_VERSION, request_id: requests()[0]!.request_id, message: 'x'})
        socket.deliver({type: 'front_page', v: PROTOCOL_VERSION, view: page(55, 2)})
        expect(requests()).toHaveLength(1)
        socket.deliver({type: 'front_page', v: PROTOCOL_VERSION, view: page(55, 2, 'Stopped')})
        expect(requests()).toHaveLength(2)
        dashboard.stop()
    })

    it("fetches once on a cold open before the first front page", () => {
        const {dashboard, sockets} = setup(); dashboard.start(); const socket = sockets[0]!; socket.hello()
        dashboard.containerDetails('alpha', vi.fn())
        socket.deliver({type: 'front_page', v: PROTOCOL_VERSION, view: page(10, 1)})
        const requests = () => socket.sent.filter(m => m.type === 'container_details')
        const details = {name: 'alpha', card: card(10, 1), history: [], uptime_seconds: null, base_image: null, mode: 'clone'}
        socket.deliver({type: 'container_details', v: PROTOCOL_VERSION, request_id: requests()[0]!.request_id, details})
        expect(requests()).toHaveLength(1)
        dashboard.stop()
    })

    it("keeps only the most recently opened unshown details", () => {
        const {dashboard, sockets} = setup(); dashboard.start(); const socket = sockets[0]!; socket.hello()
        const requests = () => socket.sent.filter(m => m.type === 'container_details')
        const open = (name: string) => {
            const close = dashboard.containerDetails(name, vi.fn())
            const details = {name, card: card(10, 1), history: [], uptime_seconds: null, base_image: null, mode: 'clone'}
            socket.deliver({type: 'container_details', v: PROTOCOL_VERSION, request_id: requests().at(-1)!.request_id, details})
            close()
        }
        for (let i = 0; i < 12; i++) open(`c${i}`)
        open('c0')  // reopened: now the most recent
        const sent = requests().length
        const cached = vi.fn()
        dashboard.containerDetails('c0', cached)
        expect(cached).toHaveBeenCalledWith(expect.objectContaining({name: 'c0'}), undefined)
        dashboard.containerDetails('c11', vi.fn())
        expect(requests()).toHaveLength(sent)  // both still cached
        const evicted = vi.fn()
        dashboard.containerDetails('c1', evicted)
        expect(evicted).not.toHaveBeenCalled()
        expect(requests()).toHaveLength(sent + 1)
        dashboard.stop()
    })
})

describe('Host history', () => {
    it('sends the selected pool in the socket request', () => {
        const {dashboard, sockets} = setup()
        dashboard.start()
        const socket = sockets[0]!
        socket.hello()
        dashboard.hostHistory('pool', vi.fn(), 'beta')
        expect(socket.sent.at(-1)).toMatchObject({type: 'host_history', v: PROTOCOL_VERSION, metric: 'pool', pool: 'beta'})
        dashboard.stop()
    })
    it('sends one request and hands its reply, or its refusal, to the caller', () => {
        const {dashboard, sockets} = setup()
        dashboard.start()
        const socket = sockets[0]!
        socket.hello()
        const receive = vi.fn()
        dashboard.hostHistory('load1', receive)
        const request = socket.sent.at(-1) as {type: string; request_id: string; metric: string}
        expect(request).toMatchObject({type: 'host_history', v: PROTOCOL_VERSION, metric: 'load1'})
        const samples = [{at: '2026-12-15T10:00:00Z', value: 1.5}]
        socket.deliver({type: 'host_history', v: PROTOCOL_VERSION, request_id: 'other', metric: 'load1', samples: [], cpus: [], now: '2026-12-15T10:00:00Z'})
        expect(receive).not.toHaveBeenCalled()
        socket.deliver({type: 'host_history', v: PROTOCOL_VERSION, request_id: request.request_id, metric: 'load1', samples, cpus: samples, now: '2026-12-15T10:00:00Z'})
        expect(receive).toHaveBeenCalledWith(expect.objectContaining({type: 'host_history', samples}))

        const refused = vi.fn()
        dashboard.hostHistory('swap', refused)
        const second = socket.sent.at(-1) as {request_id: string}
        expect(second.request_id).not.toBe(request.request_id)
        socket.deliver({type: 'host_history_error', v: PROTOCOL_VERSION, request_id: second.request_id, message: 'unknown'})
        expect(refused).toHaveBeenCalledWith(expect.objectContaining({type: 'host_history_error', message: 'unknown'}))
        dashboard.stop()
    })
    it('times out after the server view timeout and ignores the late reply', () => {
        vi.useFakeTimers()
        try {
            const {dashboard, sockets} = setup()
            dashboard.start()
            const socket = sockets[0]!
            socket.hello()
            const receive = vi.fn()
            dashboard.hostHistory('load1', receive)
            const request = socket.sent.at(-1) as {request_id: string}
            vi.advanceTimersByTime(69_999)
            expect(receive).not.toHaveBeenCalled()
            vi.advanceTimersByTime(1)
            expect(receive).toHaveBeenCalledTimes(1)
            expect(receive).toHaveBeenCalledWith(expect.objectContaining({type: 'host_history_error', request_id: request.request_id, message: 'History request timed out'}))
            socket.deliver({type: 'host_history', v: PROTOCOL_VERSION, request_id: request.request_id, metric: 'load1', samples: [], cpus: [], now: '2026-12-15T10:00:00Z'})
            expect(receive).toHaveBeenCalledTimes(1)
            dashboard.stop()
        } finally {
            vi.useRealTimers()
        }
    })
    it('fails a pending request at once when the socket drops, not at the timeout', () => {
        vi.useFakeTimers()
        try {
            const {dashboard, sockets} = setup()
            dashboard.start()
            const socket = sockets[0]!
            socket.hello()
            const receive = vi.fn()
            dashboard.hostHistory('load1', receive)
            const request = socket.sent.at(-1) as {request_id: string}
            socket.drop()
            expect(receive).toHaveBeenCalledTimes(1)
            expect(receive).toHaveBeenCalledWith(expect.objectContaining({type: 'host_history_error', request_id: request.request_id}))
            // Neither the timer nor a reply on the next connection answers it again.
            vi.advanceTimersByTime(70_000)
            socket.deliver({type: 'host_history', v: PROTOCOL_VERSION, request_id: request.request_id, metric: 'load1', samples: [], cpus: [], now: '2026-12-15T10:00:00Z'})
            expect(receive).toHaveBeenCalledTimes(1)
            dashboard.stop()
        } finally {
            vi.useRealTimers()
        }
    })
    it('fails at once while disconnected and drops a cancelled reply', () => {
        const {dashboard, sockets} = setup()
        const offline = vi.fn()
        dashboard.hostHistory('load1', offline)
        expect(offline).toHaveBeenCalledWith(expect.objectContaining({type: 'host_history_error'}))
        dashboard.start()
        const socket = sockets[0]!
        socket.hello()
        const receive = vi.fn()
        const cancel = dashboard.hostHistory('load1', receive)
        const request = socket.sent.at(-1) as {request_id: string}
        cancel()
        socket.deliver({type: 'host_history', v: PROTOCOL_VERSION, request_id: request.request_id, metric: 'load1', samples: [], cpus: [], now: '2026-12-15T10:00:00Z'})
        expect(receive).not.toHaveBeenCalled()
        dashboard.stop()
    })
})
