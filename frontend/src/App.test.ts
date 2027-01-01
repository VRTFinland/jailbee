import {config} from "@vue/test-utils"
config.global.stubs.DialogPortal = {template: "<slot />"}
import {DOMWrapper, flushPromises, mount, type VueWrapper} from "@vue/test-utils"
import userEvent from "@testing-library/user-event"
import {getByRole} from '@testing-library/dom'
import {afterEach, describe, expect, it, vi} from "vitest"
import {createMemoryHistory} from "vue-router"
import {clearToken, setToken} from "./api"
import App from "./App.vue"
import {DASHBOARD, Dashboard, type SocketLike} from "./dashboard"
import samples from './test-data/protocol-samples.json'
import {PROTOCOL_VERSION} from "./protocol"
import {createAppRouter, takeResumePath} from "./router"
import {sessionLock} from "./sessionLock"
import type {SocketHandlers} from "./socket"
import {contextMenus, globalMenuItems, menuLabel} from "./test-data/contextMenus"
import {reloadSettings, settings} from "./settings"

const closeAllPushed = vi.hoisted(() => vi.fn())
vi.mock("./pushNotifications", async (original) => ({
    ...(await original<typeof import("./pushNotifications")>()),
    closePushNotifications: closeAllPushed,
}))

function harness() {
    const sockets: {handlers: SocketHandlers; started: boolean; sent: import('./protocol').ClientMessage[]}[] = []
    const dashboard = new Dashboard((handlers): SocketLike => {
        const socket = {
            handlers,
            started: false,
            start() {
                socket.started = true
            },
            stop() {
                socket.started = false
            },
            sent: [] as import('./protocol').ClientMessage[],
            send(message: import('./protocol').ClientMessage) { socket.sent.push(message) },
        }
        sockets.push(socket)
        return socket
    })
    return {dashboard, sockets}
}

const mounted: {unmount(): void}[] = []

async function mountAt(path: string) {
    vi.stubGlobal("fetch", vi.fn(async input => String(input).endsWith("/summary") ? Response.json({title: "Session", container: "box"}) : new Response("{}", {status: 404})))
    const {dashboard, sockets} = harness()
    const router = createAppRouter(createMemoryHistory())
    await router.push(path)
    await router.isReady()
    const wrapper = mount(App, {attachTo: document.body, global: {plugins: [router], provide: {[DASHBOARD]: dashboard}}})
    mounted.push(wrapper)
    sockets[0]?.handlers.onMessage(contextMenus({names: ["alpha-1", "box"]}))
    await flushPromises()
    return {wrapper, router, dashboard, sockets}
}

/** Opens the quick-settings menu, which lists every notification (#239), with its archive open. */
async function openQueue(wrapper: VueWrapper) {
    if (!wrapper.find(NOTIFICATIONS).exists()) await wrapper.get('button.quick-trigger').trigger('click')
    await flushPromises()
    const archive = wrapper.find('button.disclosure[aria-expanded="false"]')
    if (archive.exists()) await archive.trigger('click')
}

/** Closes the quick-settings menu as Escape does. */
async function closeQueue(wrapper: VueWrapper) {
    await wrapper.get('[role="dialog"][aria-label="Quick settings"]').trigger('keydown', {key: 'Escape'})
    await flushPromises()
}

const NOTIFICATIONS = '[role="group"][aria-label="Notifications"]'

/** Picks `item` from the notification row `title`'s actions menu. */
async function chooseRowAction(scope: {get(selector: string): {trigger(event: string): Promise<void>}}, title: string, item: string) {
    const direct = document.querySelector<HTMLElement>(`[aria-label="${item}: ${title}"]`)
    if (direct) {
        direct.click()
        await flushPromises()
        return
    }
    await scope.get(`[aria-label="Actions for ${title}"]`).trigger('click')
    await flushPromises()
    const row = Array.from(document.querySelectorAll<HTMLElement>('[role="menuitem"]')).find(el => el.textContent?.trim() === item)
    expect(row, `menu item ${item}`).toBeDefined()
    row!.click()
    await flushPromises()
}

/** Opens a queue entry's log (the output dialog) from the notification list. */
async function openLog(wrapper: VueWrapper, command: string, title = command) {
    await openQueue(wrapper)
    await chooseRowAction(wrapper, title, 'Show log')
    return wrapper.get('[role="dialog"][data-command-surface]')
}

afterEach(() => {
    for (const wrapper of mounted.splice(0)) wrapper.unmount()
    clearToken()
    takeResumePath()
    vi.restoreAllMocks()
    vi.unstubAllGlobals()
})

describe("App", () => {
    it('accepts late current-view titles but rejects obsolete or locked-view updates', async () => {
        setToken('tok')
        const {wrapper, router} = await mountAt('/settings')
        const publish = (wrapper.vm.$ as unknown as {provides: Record<string, (key: string, labels: string[]) => void>}).provides['view-title']
        publish('/settings', ['Delayed title'])
        await flushPromises()
        expect(document.title).toBe('Delayed title - JailBee')
        await router.push('/')
        await flushPromises()
        publish('/settings', ['Obsolete title'])
        await flushPromises()
        expect(document.title).toBe('JailBee')
        await router.push('/locked')
        await flushPromises()
        publish('/locked', ['Secret title'])
        await flushPromises()
        expect(document.title).toBe('JailBee')
    })

    it('does not rewrite the title or favicon when a gather leaves the tab label unchanged', async () => {
        setToken('tok')
        const {dashboard} = await mountAt('/repos/alpha/sessions/claude/s')
        const {container, repoGroup, snapshotOf} = await import('./test-builders')
        const gather = () => snapshotOf([repoGroup('alpha', container('box'))]).view
        dashboard.state.view = gather()
        await flushPromises()
        expect(document.title).toBe('Session - box - alpha - JailBee')
        const title = vi.spyOn(document, 'title', 'set')
        const icon = vi.spyOn(document.querySelector('link[rel="icon"]')!, 'setAttribute')
        dashboard.state.view = gather()
        await flushPromises()
        expect(title).not.toHaveBeenCalled()
        expect(icon).not.toHaveBeenCalled()
    })

    it('updates the tab identity when navigating and clears it on lock', async () => {
        setToken('tok')
        const {router} = await mountAt('/containers/box/files/home/dev/repo/readme.md')
        expect(document.title).toBe('readme.md - box - JailBee')
        await router.push('/settings')
        await flushPromises()
        expect(document.title).toBe('Settings - JailBee')
        await router.push('/locked')
        await flushPromises()
        expect(document.title).toBe('JailBee')
    })
    it.each([
        ['image', `42.1.${'a'.repeat(64)}`, 'Pasted image'],
        ['attachment', '/tmp/jailbee-uploads/s/123-deadbeef-notes.txt', 'notes.txt'],
    ])('prefixes a session tab with its %s drawer label', async (kind, value, label) => {
        setToken('tok')
        const {router} = await mountAt('/repos/alpha/sessions/claude/s')
        const sessionTitle = document.title
        expect(sessionTitle).toBe('Session - box - alpha - JailBee')
        await router.push({query: {[kind]: value}})
        await flushPromises()
        expect(document.title).toBe(`${label} - ${sessionTitle}`)
        await router.back()
        await flushPromises()
        expect(document.title).toBe(sessionTitle)
    })

    it('keeps Mounts open on query and fragment changes but closes it on page leave', async () => {
        setToken('tok')
        const {dashboard, router} = await mountAt('/containers/box')
        const {container, repoGroup, snapshotOf} = await import('./test-builders')
        dashboard.state.view = snapshotOf([repoGroup('alpha', container('box'))]).view
        dashboard.state.actionMenus.box = [{id: 'mounts', label: 'Mounts', view: 'mounts', section: '', danger: false}]
        vi.spyOn(dashboard, 'actionView').mockReturnValue(() => {})
        await flushPromises()
        const user = userEvent.setup()
        await user.click(getByRole(document.body, 'button', {name: 'Actions for box'}))
        await user.click(getByRole(document.body, 'menuitem', {name: 'Mounts'}))
        const dialog = '[role="dialog"][aria-labelledby]'
        const mountsOpen = () => [...document.querySelectorAll(dialog)].some(node => node.textContent?.includes('Mounts — box'))
        expect(mountsOpen()).toBe(true)
        await router.push('/containers/box?section=details#mounts')
        await flushPromises()
        expect(mountsOpen()).toBe(true)
        await router.push('/containers/other')
        await flushPromises()
        expect(mountsOpen()).toBe(false)
    })
    it('announces a held build update while a draft keeps the page', async () => {
        const {updateReady} = await import('./reloadDrafts')
        setToken('tok')
        const {wrapper} = await mountAt('/')
        expect(wrapper.find('[role="status"].outdated').exists()).toBe(false)
        updateReady.value = true
        try {
            await flushPromises()
            expect(wrapper.get('[role="status"].outdated').text()).toBe('A new version is ready; it will load when your draft is sent or cleared.')
        } finally { updateReady.value = false }
    })

    it('delivers persisted enabled notifications and closes them when login ends', async () => {
        setToken('tok')
        vi.stubGlobal('isSecureContext', true)
        vi.spyOn(document, 'hidden', 'get').mockReturnValue(true)
        const close = vi.fn()
        const shown = vi.fn()
        vi.stubGlobal('Notification', class {static permission = 'granted'; close = close; constructor(title: string, options: NotificationOptions) { shown(title, options) }})
        const {dashboard, sockets, router} = await mountAt('/')
        dashboard.state.notificationSettings = {toast_types: ['questions', 'waiting', 'action_failed', 'agent'], browser_enabled: true, enabled_types: ['waiting']}
        sockets[0].handlers.onMessage({type: 'notifications', v: PROTOCOL_VERSION, entries: []})
        await flushPromises()
        sockets[0].handlers.onMessage({type: 'notifications', v: PROTOCOL_VERSION, entries: [{key: 'wait', type: 'waiting', container: 'alpha-one', session: 's1', title: 'Waiting', body: 'Needs input', created_at: '2026-11-28T12:00:00Z', resolved: false, prefix: 'alpha', repo_root: null, agent: 'claude', source: null}]})
        await flushPromises()
        expect(shown).toHaveBeenCalledWith('Waiting', expect.objectContaining({body: 'Needs input', tag: 'wait'}))
        await router.push('/login')
        await flushPromises()
        expect(close).toHaveBeenCalledOnce()
    })

    it('closes the notifications it showed when the session locks, and treats the unlocked replay as history', async () => {
        setToken('tok')
        vi.stubGlobal('isSecureContext', true)
        vi.spyOn(document, 'hidden', 'get').mockReturnValue(true)
        const close = vi.fn()
        const shown = vi.fn()
        vi.stubGlobal('Notification', class {static permission = 'granted'; close = close; constructor(title: string) { shown(title) }})
        const {dashboard, sockets, router} = await mountAt('/')
        dashboard.state.notificationSettings = {toast_types: ['questions', 'waiting', 'action_failed', 'agent'], browser_enabled: true, enabled_types: ['waiting']}
        sockets[0].handlers.onMessage({type: 'notifications', v: PROTOCOL_VERSION, entries: []})
        await flushPromises()
        const notice = {key: 'wait', type: 'waiting' as const, container: 'alpha-one', session: 's1', title: 'Waiting', body: 'Needs input', created_at: '2026-11-28T12:00:00Z', resolved: false, prefix: 'alpha', repo_root: null, agent: 'claude', source: null}
        sockets[0].handlers.onMessage({type: 'notifications', v: PROTOCOL_VERSION, entries: [notice]})
        await flushPromises()
        expect(shown).toHaveBeenCalledOnce()

        sockets[0].handlers.onMessage({type: 'locked', v: PROTOCOL_VERSION})
        await flushPromises()

        expect(router.currentRoute.value.name).toBe('locked')
        expect(close).toHaveBeenCalledOnce()
        expect(closeAllPushed).toHaveBeenCalledOnce()
        await router.push('/')
        await flushPromises()
        dashboard.state.notificationSettings = {toast_types: ['questions', 'waiting', 'action_failed', 'agent'], browser_enabled: true, enabled_types: ['waiting']}
        sockets[0].handlers.onMessage({type: 'notifications', v: PROTOCOL_VERSION, entries: [notice]})
        await flushPromises()
        expect(shown).toHaveBeenCalledOnce()
    })

    describe('an unlock whose lock this tab was never told of (#289)', () => {
        const status = (state: string) => ({state, idle_seconds: 600, forced: false, device_name: 'boox'})
        /** The app past its start, with the server's lock status answering `state()`. */
        async function mountWithLock(path: string, state: () => string) {
            setToken('tok')
            sessionLock.reset()
            const app = await mountAt(path)
            vi.stubGlobal('fetch', vi.fn(async input => String(input) === '/api/session/lock'
                ? Response.json(status(state())) : new Response('{}', {status: 404})))
            await sessionLock.refresh()
            await flushPromises()
            return app
        }
        afterEach(() => sessionLock.reset())

        it('leaves a page that was not locked where it is, typed text included', async () => {
            const {router, sockets, wrapper} = await mountWithLock('/settings', () => 'unlocked')
            const input = wrapper.get<HTMLInputElement>('input[type="password"], input[type="text"], input:not([type])')
            await input.setValue('24')
            const navigated = vi.fn()
            router.afterEach(navigated)
            sockets[0].sent.length = 0

            sockets[0].handlers.onMessage({type: 'unlocked', v: PROTOCOL_VERSION})
            await flushPromises()

            expect(sockets[0].sent.map(m => m.type), 'the unlock was acted on').toContain('get_card_settings')
            expect(navigated).not.toHaveBeenCalled()
            expect(input.element.isConnected).toBe(true)
            expect(input.element.value).toBe('24')
        })

        it('leaves the lock screen on unlocked', async () => {
            let state = 'locked'
            const {router, sockets} = await mountWithLock('/repos/alpha', () => state)
            expect(router.currentRoute.value.name).toBe('locked')

            state = 'unlocked'
            sockets[0].handlers.onMessage({type: 'unlocked', v: PROTOCOL_VERSION})
            await flushPromises()

            expect(router.currentRoute.value.fullPath).toBe('/repos/alpha')
        })

        it('leaves the lock screen when its socket connects after the unlock', async () => {
            let state = 'locked'
            const {router, sockets} = await mountWithLock('/repos/alpha', () => state)
            expect(router.currentRoute.value.name).toBe('locked')
            sockets[0].handlers.onConnectionChange?.(false)
            state = 'unlocked'
            sockets[0].sent.length = 0

            sockets[0].handlers.onConnectionChange?.(true)
            sockets[0].handlers.onMessage({type: 'hello', v: PROTOCOL_VERSION, device_name: 'boox', build_id: null} as never)
            await flushPromises()

            expect(router.currentRoute.value.fullPath).toBe('/repos/alpha')
            expect(sockets[0].sent.map(m => m.type)).toContain('get_card_settings')
        })

        describe('with the status request failing on the new connection', () => {
            afterEach(() => { vi.useRealTimers() })
            /** At the lock screen, reconnected after the unlock, its first status request failed. */
            async function missedUnlock() {
                let state = 'locked', up = true, asked = 0
                const app = await mountWithLock('/repos/alpha', () => {
                    asked++
                    if (!up) throw new TypeError('offline')
                    return state
                })
                expect(app.router.currentRoute.value.name).toBe('locked')
                vi.useFakeTimers()
                const {handlers} = app.sockets[0]
                handlers.onConnectionChange?.(false)
                state = 'unlocked'
                up = false
                handlers.onConnectionChange?.(true)
                asked = 0
                handlers.onMessage({type: 'hello', v: PROTOCOL_VERSION, device_name: 'boox', build_id: null} as never)
                await vi.advanceTimersByTimeAsync(0)
                expect(asked).toBe(1)
                up = true
                return {...app, handlers, asked: () => asked}
            }

            it('asks again and leaves the lock screen', async () => {
                const {router} = await missedUnlock()
                expect(router.currentRoute.value.name).toBe('locked')

                await vi.advanceTimersByTimeAsync(1_000)

                expect(router.currentRoute.value.fullPath).toBe('/repos/alpha')
            })

            it('asks no more while disconnected', async () => {
                const {handlers, asked} = await missedUnlock()

                handlers.onConnectionChange?.(false)
                await vi.advanceTimersByTimeAsync(3_600_000)

                expect(asked()).toBe(1)
            })

            it('asks no more once the app is gone', async () => {
                const {asked, wrapper, dashboard} = await missedUnlock()

                wrapper.unmount()
                mounted.splice(mounted.indexOf(wrapper), 1)
                dashboard.state.connected = true // the stopped socket's close has not come in yet
                await vi.advanceTimersByTimeAsync(3_600_000)

                expect(asked()).toBe(1)
            })
        })
    })

    it('treats notices in the first replay after page load as seen and shows only later ones', async () => {
        setToken('tok')
        vi.stubGlobal('isSecureContext', true)
        vi.spyOn(document, 'hidden', 'get').mockReturnValue(true)
        const shown = vi.fn()
        vi.stubGlobal('Notification', class {static permission = 'granted'; close = vi.fn(); constructor(title: string) { shown(title) }})
        const {dashboard, sockets} = await mountAt('/')
        dashboard.state.notificationSettings = {toast_types: ['questions', 'waiting', 'action_failed', 'agent'], browser_enabled: true, enabled_types: ['waiting', 'agent']}
        const old = {key: 'old', type: 'waiting' as const, container: 'alpha-one', session: 's1', title: 'History', body: null, created_at: '2026-11-28T12:00:00Z', resolved: false, prefix: 'alpha', repo_root: null, agent: 'claude', source: null}
        sockets[0].handlers.onMessage({type: 'notifications', v: PROTOCOL_VERSION, entries: [old]})
        await flushPromises()
        expect(shown).not.toHaveBeenCalled()
        sockets[0].handlers.onMessage({type: 'notifications', v: PROTOCOL_VERSION, entries: [old, {...old, key: 'new', type: 'agent', title: 'Fresh'}]})
        await flushPromises()
        expect(shown.mock.calls).toEqual([['Fresh']])
    })

    it('renders short toast titles and bodies without changing paths or other container identities', async () => {
        setToken('tok')
        const {dashboard, sockets, wrapper} = await mountAt('/')
        const view = structuredClone(samples.front_pages.agent_sessions) as import('./protocol').FrontPageView
        view.repos[0]!.containers[0]!.name = 'alpha-one'
        view.repos[0]!.containers[0]!.short_name = 'work (one)'
        dashboard.state.view = view
        const push = async (entries: import('./protocol').UserNotification[]) => {
            sockets[0].handlers.onMessage({type: 'notifications', v: PROTOCOL_VERSION, entries})
            await flushPromises()
        }
        await push([])
        await push([{key: 'fresh', type: 'agent', container: 'alpha-one', session: null, title: 'alpha-one needs attention', body: 'alpha-one finished /tmp/alpha-one/log; alpha-one-long remains', created_at: '2026-11-28T12:00:00Z', resolved: false, prefix: 'alpha', repo_root: null, agent: null, source: null}])
        expect(wrapper.get('.toast-stack').text()).toContain('work (one) needs attention')
        expect(wrapper.get('.toast-stack').text()).toContain('work (one) finished /tmp/alpha-one/log; alpha-one-long remains')
    })

    it('qualifies ambiguous notification toast names across visible repositories', async () => {
        setToken('tok')
        const {dashboard, sockets, wrapper} = await mountAt('/')
        const view = structuredClone(samples.front_pages.agent_sessions) as import('./protocol').FrontPageView
        const row = view.repos[0]!.containers[0]!
        view.repos = ['alpha', 'beta'].map(prefix => ({...view.repos[0]!, prefix, containers: [{...row, name: `${prefix}-main`, short_name: 'main'}]}))
        dashboard.state.view = view
        sockets[0].handlers.onMessage({type: 'notifications', v: PROTOCOL_VERSION, entries: []})
        await flushPromises()
        sockets[0].handlers.onMessage({type: 'notifications', v: PROTOCOL_VERSION, entries: ['alpha', 'beta'].map(prefix => ({key: prefix, type: 'agent', container: `${prefix}-main`, session: null, title: `${prefix}-main needs attention`, body: null, created_at: '2026-12-03T00:00:00Z', resolved: false, prefix, repo_root: null, agent: null, source: null}))})
        await flushPromises()
        expect(wrapper.get('[role="status"][aria-label="Action feedback"]').text()).toContain('alpha/main needs attention')
        expect(wrapper.get('[role="status"][aria-label="Action feedback"]').text()).toContain('beta/main needs attention')
    })

    const oneShot = {key: 'k', type: 'agent' as const, container: 'alpha-one', session: null as string | null, title: 'Done', body: null, created_at: '2026-11-28T12:00:00Z', resolved: false, prefix: 'alpha', repo_root: null, agent: null as string | null, source: null}
    const resolved = (sent: import('./protocol').ClientMessage[]) => sent.filter(m => m.type === 'resolve_notification').map(m => (m as {key: string}).key)

    it('opening a session resolves that session\'s one-shot notices only', async () => {
        setToken('tok')
        vi.spyOn(document, 'hidden', 'get').mockReturnValue(false)
        const {sockets} = await mountAt('/repos/alpha/sessions/claude/s1')
        sockets[0].handlers.onMessage({type: 'notifications', v: PROTOCOL_VERSION, entries: [
            {...oneShot, key: 'mine', session: 's1', agent: 'claude'},
            {...oneShot, key: 'other-session', session: 's2', agent: 'claude'},
            {...oneShot, key: 'waiting', type: 'waiting', session: 's1', agent: 'claude'},
            {...oneShot, key: 'container-only'},
        ]})
        await flushPromises()
        expect(resolved(sockets[0].sent)).toEqual(['mine'])
    })

    it('opening a container resolves its container-only one-shot notices', async () => {
        setToken('tok')
        vi.spyOn(document, 'hidden', 'get').mockReturnValue(false)
        const {sockets} = await mountAt('/containers/alpha-one')
        sockets[0].handlers.onMessage({type: 'notifications', v: PROTOCOL_VERSION, entries: [
            {...oneShot, key: 'child', type: 'child'},
            {...oneShot, key: 'failed', type: 'action_failed'},
            {...oneShot, key: 'session-message', session: 's1', agent: 'claude'},
            {...oneShot, key: 'elsewhere', container: 'beta-one'},
            {...oneShot, key: 'already', resolved: true},
        ]})
        await flushPromises()
        expect(resolved(sockets[0].sent)).toEqual(['child', 'failed'])
    })

    it('a push click resolves its notice once the replay arrived and drops the key from the URL', async () => {
        setToken('tok')
        const {sockets, router} = await mountAt('/?notice=' + encodeURIComponent('["action","7"]'))
        expect(resolved(sockets[0].sent)).toEqual([])
        sockets[0].handlers.onMessage({type: 'notifications', v: PROTOCOL_VERSION, entries: [{...oneShot, key: '["action","7"]', container: '', type: 'action_succeeded'}]})
        await flushPromises()
        expect(resolved(sockets[0].sent)).toEqual(['["action","7"]'])
        expect(router.currentRoute.value.fullPath).toBe('/')
    })

    it("badges the title and favicon from authoritative notifications and clears them on logout", async () => {
        setToken("tok")
        const icon = document.createElement("link")
        icon.rel = "icon"
        icon.href = "/icon-192.png"
        document.head.append(icon)
        const createIcon = vi.fn((_blob: Blob) => 'blob:notification-badge')
        Object.defineProperty(URL, 'createObjectURL', {value: createIcon, configurable: true})
        Object.defineProperty(URL, 'revokeObjectURL', {value: vi.fn(), configurable: true})
        const {sockets, router} = await mountAt("/")
        const entry = {key: "waiting-1", type: "waiting" as const, container: "alpha-one", session: "s1", title: "Waiting", body: null, created_at: "2026-11-28T12:00:00Z", resolved: false, prefix: "alpha", repo_root: null, agent: "claude", source: null}
        const publish = async (entries: typeof entry[]) => {
            sockets[0]!.handlers.onMessage({type: "notifications", v: PROTOCOL_VERSION, entries})
            await flushPromises()
        }
        await publish([entry, {...entry, key: "questions-1", type: "questions" as "waiting", session: "s2"}])
        expect(document.title).toBe("(2) JailBee")
        expect(icon.href).toBe('blob:notification-badge')
        const badge = await createIcon.mock.calls.at(-1)![0].text()
        expect(badge).toContain('<image href="data:image/png')
        expect(badge).toContain('fill="#f5b700"')
        expect(badge).not.toContain('<text')
        await publish([{...entry, resolved: true}, {...entry, key: "questions-1", session: "s2"}])
        expect(document.title).toBe("(1) JailBee")
        expect(await createIcon.mock.calls.at(-1)![0].text()).not.toContain('<text')
        await publish([{...entry, resolved: true}])
        expect(document.title).toBe("JailBee")
        expect(icon.getAttribute("href")).toBe("/icon-192.png")
        await publish([entry])
        await router.push("/login")
        await flushPromises()
        expect(document.title).toBe("JailBee")
        expect(icon.getAttribute("href")).toBe("/icon-192.png")
        icon.remove()
    })

    it("clears the title count and returns the plain icon after every action entry is dismissed from the queue", async () => {
        setToken("tok")
        settings.displayProfile = 'normal'
        const icon = document.createElement("link")
        icon.rel = "icon"
        icon.href = "/icon-192.png"
        document.head.append(icon)
        Object.defineProperty(URL, 'createObjectURL', {value: vi.fn(() => 'blob:dot'), configurable: true})
        Object.defineProperty(URL, 'revokeObjectURL', {value: vi.fn(), configurable: true})
        const {wrapper, sockets} = await mountAt("/")
        const socket = sockets[0]!
        const notice = (id: number, resolved: boolean) => ({key: `["action","${id}"]`, type: "action_failed" as const, container: "alpha-one", session: null, title: "Action failed", body: null, created_at: "2026-11-28T12:00:00Z", resolved, prefix: "alpha", repo_root: null, agent: null, source: null})
        const entry = (id: number) => ({entry_id: id, argv: ['stop', 'beta'], target: 'beta', origin: 'Boox', transport: 'web', state: 'failed', finished: true, output: 'failure\n'})
        const push = async (message: object) => {
            socket.handlers.onMessage(message as never)
            await flushPromises()
        }
        await push({type: 'action_menus', v: PROTOCOL_VERSION, disabled: false})
        await push({type: 'action_state', v: PROTOCOL_VERSION, entries: [entry(1), entry(2)]})
        await push({type: 'notifications', v: PROTOCOL_VERSION, entries: [notice(1, false), notice(2, false)]})
        expect(document.title).toBe("(2) JailBee")
        expect(icon.href).toBe("blob:dot")
        // The failed entries are gone, their notices left; a newly finished entry joins them.
        push({type: 'action_state', v: 16, entries: [{entry_id: 3, argv: ['git', 'pull', 'alpha'], target: 'alpha', origin: 'Boox', transport: 'web', state: 'done', finished: true}]})
        await flushPromises()
        await openQueue(wrapper)
        await wrapper.get('[aria-label^="Dismiss all"]').trigger('click')
        // Dismiss all puts every row away through the service's dismiss model.
        expect(socket.sent.filter(message => (message as {type: string}).type === 'dismiss_notification').map(message => (message as unknown as {key: string}).key).sort())
            .toEqual(['["action","1"]', '["action","2"]', '["action","3"]'])
        // The service archives the notices and acknowledges the finished entry.
        await push({type: 'notifications', v: PROTOCOL_VERSION, entries: [{...notice(1, false), archived: true}, {...notice(2, false), archived: true}, {...notice(3, true), type: 'action_succeeded'}]})
        expect(document.title).toBe("JailBee")
        expect(icon.getAttribute("href")).toBe("/icon-192.png")
        icon.remove()
    })

    it("counts in the tab title exactly the waiting items the notification list lists", async () => {
        setToken("tok")
        settings.displayProfile = 'normal'
        Object.defineProperty(URL, 'createObjectURL', {value: vi.fn(() => 'blob:dot'), configurable: true})
        Object.defineProperty(URL, 'revokeObjectURL', {value: vi.fn(), configurable: true})
        vi.spyOn(document, 'hidden', 'get').mockReturnValue(false)
        const {wrapper, sockets} = await mountAt("/")
        const socket = sockets[0]!
        const push = async (message: object) => {
            socket.handlers.onMessage(message as never)
            await flushPromises()
        }
        const base = {container: "alpha-one", session: null as string | null, body: null, created_at: "2026-11-28T12:00:00Z", resolved: false, prefix: "alpha", repo_root: null, agent: null as string | null, source: null}
        await push({type: 'action_menus', v: PROTOCOL_VERSION, disabled: false})
        await push({type: 'action_state', v: PROTOCOL_VERSION, entries: [
            {entry_id: 1, argv: ['stop', 'beta'], target: 'beta', origin: 'Boox', transport: 'web', state: 'failed', finished: true, output: 'failure\n'},
            {entry_id: 2, argv: ['new', 'gamma'], target: 'gamma', origin: 'Boox', transport: 'web', state: 'running', finished: false, output: ''},
            {entry_id: 3, argv: ['start', 'delta'], target: 'delta', origin: 'Boox', transport: 'web', state: 'done', finished: true, output: ''},
        ]})
        await push({type: 'notifications', v: PROTOCOL_VERSION, entries: [
            // The failed entry's own notice: the entry row stands for it.
            {...base, key: '["action","1"]', type: 'action_failed', container: 'beta', title: 'Action failed: stop beta'},
            // An action notice whose entry an older service dismissed.
            {...base, key: '["action","9"]', type: 'action_succeeded', title: 'Action succeeded: start alpha-one'},
            {...base, key: 'wait', type: 'waiting', session: 's1', agent: 'claude', title: 'alpha-one: session s1 is waiting'},
            {...base, key: 'ask', type: 'questions', session: 's2', agent: 'claude', title: 'alpha-one: session s2 has questions'},
            {...base, key: 'msg', type: 'agent', session: 's1', agent: 'claude', title: 'Build finished'},
            {...base, key: 'child', type: 'child', container: 'gone-child', title: 'gone-child: done'},
            {...base, key: 'old', type: 'agent', title: 'Already seen', resolved: true},
            // Opening the container resolved this notice; its entry still waits to be dismissed.
            {...base, key: '["action","3"]', type: 'action_succeeded', container: 'delta', title: 'Action succeeded: start delta', resolved: true},
        ]})
        await openQueue(wrapper)
        const sheet = wrapper.get(NOTIFICATIONS)
        const listed = sheet.findAll('.notification-row').filter(row => ['question', 'waiting', 'failed'].includes(row.attributes('data-kind') ?? ''))
        const count = Number(/^\((\d+)\) JailBee$/.exec(document.title)?.[1] ?? 0)
        expect(count).toBe(listed.length)
        expect(count).toBe(3)
        // Informational rows remain reachable: under Recent, or inside the explicitly opened archive.
        for (const title of ['stop beta', 'start delta', 'Action succeeded: start alpha-one', 'alpha-one: session s1 is waiting', 'alpha-one: session s2 has questions', 'Build finished', 'gone-child: done']) {
            expect(sheet.text()).toContain(title)
        }
        expect(sheet.text()).not.toContain('Already seen')
    })

    it("has quick settings on every route, shares full-page settings and resets context on navigation", async () => {
        reloadSettings()
        setToken("tok")
        const {wrapper, router} = await mountAt("/")
        const icon = () => wrapper.get('[aria-label="Quick settings"][aria-haspopup]')
        await icon().trigger("click")
        await wrapper.get('.quick-panel button[title="Settings · F2"]').trigger("click")
        await flushPromises()
        expect(router.currentRoute.value.name).toBe("front")
        expect(wrapper.find('[role="dialog"][aria-label="Settings"]').exists()).toBe(true)
        await wrapper.get('[role="dialog"][aria-label="Settings"] input.body-size').setValue("17")
        await wrapper.get('[aria-label="Close settings"]').trigger("click")
        await flushPromises()
        await router.push('/settings')
        await flushPromises()
        expect(router.currentRoute.value.name).toBe("settings")
        expect(wrapper.find(".quick-panel").exists()).toBe(false)
        expect(wrapper.get("input.body-size").element).toHaveProperty("value", "17")
        await wrapper.get("input.body-size").setValue("20")
        await icon().trigger("click")
        expect(wrapper.get(".quick-panel").text()).not.toContain("Body: 20px")
        expect(settings.bodyFontSize).toBe(20)
        await router.push("/containers/alpha-1")
        await flushPromises()
        expect(wrapper.find(".quick-panel").exists()).toBe(false)
        await icon().trigger("click")
        expect(wrapper.find(".view-heading").exists()).toBe(false)
        await router.push("/repos/alpha/sessions/claude/session-1")
        await flushPromises()
        await icon().trigger("click")
        await wrapper.get('button[title="Settings · F2"]').trigger("click")
        await flushPromises()
        expect(wrapper.find('[aria-label="Show thinking"]').exists()).toBe(true)
    })

    it("traps focus in settings and restores the menu trigger on close", async () => {
        setToken("tok")
        const {wrapper} = await mountAt("/")
        const trigger = wrapper.get('[aria-label="Quick settings"][aria-haspopup]')
        await trigger.trigger("click")
        await wrapper.get('button[title="Settings · F2"]').trigger("click")
        await flushPromises()
        const dialog = wrapper.get('[role="dialog"][aria-label="Settings"]')
        expect(dialog.element.contains(document.activeElement)).toBe(true)
        await userEvent.setup().tab({shift: true})
        expect(document.activeElement).toBe(wrapper.get('[aria-label="Agent context"]').element)
        await wrapper.get('[aria-label="Close settings"]').trigger("click")
        await new Promise(resolve => setTimeout(resolve, 20))
        await flushPromises()
        expect(wrapper.find('[role="dialog"][aria-label="Settings"]').exists()).toBe(false)
    })

    it("reopens settings on Forward and closes it with one history step after reopening", async () => {
        setToken("tok")
        history.replaceState({}, "")
        const {wrapper, router} = await mountAt("/")
        const dialog = () => wrapper.find('[role="dialog"][aria-label="Settings"]')
        const open = async () => {
            await wrapper.get('[aria-label="Quick settings"][aria-haspopup]').trigger("click")
            await wrapper.get('button[title="Settings · F2"]').trigger("click")
            await flushPromises()
        }
        const traverse = async (direction: "back" | "forward") => {
            const popped = new Promise(resolve => window.addEventListener("popstate", resolve, {once: true}))
            history[direction]()
            await popped
            await flushPromises()
        }
        history.scrollRestoration = "auto"
        await open()
        expect(history.scrollRestoration).toBe("manual")
        expect(dialog().exists()).toBe(true)
        await traverse("back")
        expect(dialog().exists()).toBe(false)
        await traverse("forward")
        expect(dialog().exists()).toBe(true)
        const closed = new Promise(resolve => window.addEventListener("popstate", resolve, {once: true}))
        await wrapper.get('[aria-label="Close settings"]').trigger("click")
        await closed
        await flushPromises()
        expect(dialog().exists()).toBe(false)
        await open()
        const reopenedClose = new Promise(resolve => window.addEventListener("popstate", resolve, {once: true}))
        await wrapper.get('[aria-label="Close settings"]').trigger("click")
        await reopenedClose
        await flushPromises()
        expect(dialog().exists()).toBe(false)
        expect(router.currentRoute.value.name).toBe("front")
    })

    it("keeps the title bar and returns focus after settings closes", async () => {
        reloadSettings()
        setToken("tok")
        history.replaceState({}, "")
        const {wrapper} = await mountAt("/")
        await wrapper.get('[aria-label="Quick settings"][aria-haspopup]').trigger("click")
        await wrapper.get('button[title="Settings · F2"]').trigger("click")
        await flushPromises()
        expect(wrapper.find('[role="switch"][aria-label="Show title bar"]').exists()).toBe(false)
        const closed = new Promise(resolve => window.addEventListener("popstate", resolve, {once: true}))
        await wrapper.get('[aria-label="Close settings"]').trigger("click")
        await closed
        await flushPromises()
        expect(wrapper.find('.title-bar').exists()).toBe(true)
        expect(document.activeElement).toBe(wrapper.get('[aria-label="Quick settings"][aria-haspopup]').element)
    })

    it('opens the exact command question from a cold deep link after the authoritative list arrives', async () => {
        setToken('tok')
        const {wrapper, router, sockets} = await mountAt('/?commandQuestion=9:2')
        expect(wrapper.find('[aria-label="Command question"]').exists()).toBe(false)
        expect(router.currentRoute.value.query.commandQuestion).toBe('9:2')
        sockets[0].handlers.onMessage({type: 'action_questions', v: PROTOCOL_VERSION, questions: [{entry_id: 9, question_id: 2, can_answer: true, reason: null, show_now: false, prompt: {id: 2, kind: 'text', question: 'Exact question?', options: []}}]})
        await flushPromises()
        expect(wrapper.get('[aria-label="Command question"]').text()).toContain('Exact question?')
        expect(router.currentRoute.value.query.commandQuestion).toBeUndefined()
    })

    it('consumes a stale deep link without opening its successor', async () => {
        setToken('tok')
        const {wrapper, router, sockets} = await mountAt('/?commandQuestion=9:2')
        sockets[0].handlers.onMessage({type: 'action_questions', v: PROTOCOL_VERSION, questions: [{entry_id: 9, question_id: 3, can_answer: true, reason: null, show_now: true, prompt: {id: 3, kind: 'text', question: 'Successor?', options: []}}]})
        await flushPromises()
        expect(wrapper.find('[aria-label="Command question"]').exists()).toBe(false)
        expect(router.currentRoute.value.query.commandQuestion).toBeUndefined()
    })

    it.each(['confirm', 'choose_one', 'choose_many', 'text', 'secret'] as const)('answers a command %s prompt through its own controls', async kind => {
        setToken('tok')
        const {wrapper, sockets} = await mountAt('/')
        const socket = sockets[0]
        socket.handlers.onMessage({type: 'action_menus', v: 15, disabled: false})
        socket.handlers.onMessage({type: 'action_questions', v: 15, questions: [{entry_id: 9, question_id: 2, can_answer: true, reason: null, show_now: true,
            prompt: {id: 2, kind, question: 'Command question?', options: [{id: 'opt', title: 'Target title', label: 'target'}], default: kind === 'confirm' ? true : kind === 'choose_many' ? ['opt'] : kind === 'choose_one' ? 'opt' : 'initial'}}]})
        await flushPromises()
        const dialog = wrapper.get('[aria-label="Command question"]')
        expect(dialog.text()).toContain('Command question?')
        if (kind === 'secret') expect(dialog.get('input').attributes('type')).toBe('password')
        await dialog.get('form').trigger('submit')
        expect(socket.sent.at(-1)).toMatchObject({type: 'answer_question', entry_id: 9, question_id: 2, disposition: 'answer', value: kind === 'confirm' ? true : kind === 'choose_many' ? ['opt'] : kind === 'choose_one' ? 'opt' : 'initial'})
    })


    it('retains a secret draft when another pending question updates', async () => {
        setToken('tok')
        const {wrapper, sockets} = await mountAt('/')
        const socket = sockets[0]
        socket.handlers.onMessage({type: 'action_menus', v: 15, disabled: false})
        const question = {entry_id: 9, question_id: 2, can_answer: true, reason: null, show_now: true, prompt: {id: 2, kind: 'secret' as const, question: 'Token?', options: []}}
        socket.handlers.onMessage({type: 'action_questions', v: 15, questions: [question]})
        await flushPromises()
        await wrapper.get('[aria-label="Command question"] input').setValue('private-draft')
        socket.handlers.onMessage({type: 'action_questions', v: 15, questions: [{...question, show_now: false, prompt: {...question.prompt}}, {...question, entry_id: 10, show_now: false}]})
        await flushPromises()
        expect(wrapper.get('[aria-label="Command question"] input').element).toHaveProperty('value', 'private-draft')
    })

    it('shows why a question cannot be answered without exposing answer or cancel controls', async () => {
        setToken('tok')
        const {wrapper, sockets} = await mountAt('/')
        sockets[0].handlers.onMessage({type: 'action_menus', v: 15, disabled: false})
        sockets[0].handlers.onMessage({type: 'action_questions', v: 15, questions: [{entry_id: 9, question_id: 2, can_answer: false, reason: 'Answer locally', show_now: true, prompt: {id: 2, kind: 'text', question: 'Name?', options: []}}]})
        await flushPromises()
        const dialog = wrapper.get('[aria-label="Command question"]')
        expect(dialog.text()).toContain('Answer locally')
        expect(dialog.get('button[type="submit"]').attributes()).toHaveProperty('disabled')
        expect(dialog.get('[data-cancel]').attributes()).toHaveProperty('disabled')
    })

    it('keeps observer questions pending, defers locally, cancels explicitly and closes on another dashboard resolution', async () => {
        setToken('tok')
        const {wrapper, sockets} = await mountAt('/')
        const socket = sockets[0]
        socket.handlers.onMessage({type: 'action_menus', v: 15, disabled: false})
        const question = {entry_id: 9, question_id: 2, can_answer: true, reason: null, show_now: false, prompt: {id: 2, kind: 'text' as const, question: 'New name?', options: [], default: 'old'}}
        socket.handlers.onMessage({type: 'action_questions', v: 15, questions: [question]})
        await flushPromises()
        expect(wrapper.find('[aria-label="Command question"]').exists()).toBe(false)
        // A question whose entry has not arrived yet still counts as waiting.
        await wrapper.get('button.quick-trigger').trigger('click')
        await flushPromises()
        expect(wrapper.get('button.quick-trigger').attributes('aria-label')).toContain('1 question waiting')
        await wrapper.get('button[aria-label="Answer: New name?"]').trigger('click')
        await flushPromises()
        expect(wrapper.find('[aria-label="Command question"]').exists()).toBe(true)
        expect(wrapper.find(NOTIFICATIONS).exists()).toBe(false)
        await wrapper.get('[aria-label="Later question"]').trigger('click')
        expect(socket.sent.at(-1)).toMatchObject({type: 'answer_question', disposition: 'later'})
        await flushPromises()
        expect(wrapper.find('[aria-label="Command question"]').exists()).toBe(false)
        await openQueue(wrapper)
        await chooseRowAction(wrapper, 'New name?', 'Answer')
        await wrapper.get('[aria-label="Command question"] button[type="button"][data-cancel]').trigger('click')
        expect(socket.sent.at(-1)).toMatchObject({type: 'answer_question', disposition: 'cancel'})
        socket.handlers.onMessage({type: 'question_resolved', v: 15, entry_id: 9, question_id: 2, answered_by: 'terminal'})
        await flushPromises()
        expect(wrapper.find('[aria-label="Command question"]').exists()).toBe(false)
        expect(wrapper.find('[aria-label="Answer pending question: New name?"]').exists()).toBe(false)
    })

    it('opens the New container form from an empty repository heading on front and repo pages', async () => {
        setToken('tok')
        reloadSettings()
        settings.containerFilter = 'all'
        const {wrapper, router, sockets} = await mountAt('/')
        const socket = sockets[0]
        const push = socket.handlers.onMessage
        socket.handlers.onConnectionChange?.(true)
        push({type: 'front_page', v: 17, view: {seq: 1, gathered_at: '', stale: false, stale_reason: null, columns: [], repos: [{prefix: 'alpha', containers: []}]}})
        push({type: 'action_menus', v: 17, disabled: false, repositories: {alpha: [{id: 'new-alpha', label: 'New container…', section: '', danger: false, context: 'repository', target: 'repo:alpha'}]}})
        vi.mocked(fetch).mockImplementation(async (input, options) => {
            if (input !== '/api/repos/alpha/new-container') return new Response('{}', {status: 404})
            if (options?.method === 'POST') {
                if (JSON.parse(String(options.body)).branch === 'blocked') {
                    return Response.json({detail: 'Creation not allowed for this repository.'}, {status: 409})
                }
                return Response.json({entry_id: 10, initiated: true})
            }
            return Response.json({default_branch: 'dev', branches: ['dev', 'feature/local']})
        })
        await flushPromises()
        for (const path of ['/', '/repos/alpha']) {
            await router.push(path)
            await flushPromises()
            await wrapper.get('[aria-label="Actions for repository alpha"]').trigger('click')
            await flushPromises()
            const item = Array.from(document.querySelectorAll<HTMLElement>('[role="menuitem"]')).find(item => menuLabel(item) === 'New container…')!
            expect(item).toBeDefined()
            item.click()
            await flushPromises()
            const dialog = getByRole(wrapper.element, 'dialog', {name: 'New container'})
            const branch = getByRole(dialog, 'textbox', {name: 'New branch'}) as HTMLInputElement
            const base = getByRole(dialog, 'combobox', {name: 'Base branch'}) as HTMLInputElement
            expect(base.value).toBe('dev')
            expect(Array.from(base.list!.options, option => option.value)).toEqual(['dev', 'feature/local'])
            expect(socket.sent.some(m => m.type === 'run_menu_item')).toBe(false)
            if (path === '/') {
                await new DOMWrapper(branch).setValue('blocked')
                await new DOMWrapper(base).setValue('origin/unlisted')
                getByRole(dialog, 'button', {name: 'Create'}).click()
                await flushPromises()
                expect(getByRole(dialog, 'alert').textContent?.trim()).toBe('Creation not allowed for this repository.')
                expect(branch.value).toBe('blocked')
                expect(base.value).toBe('origin/unlisted')
                await new DOMWrapper(branch).setValue('work/review')
                await new DOMWrapper(base).setValue('origin/unlisted')
                getByRole(dialog, 'button', {name: 'Create'}).click()
                await flushPromises()
                expect(fetch).toHaveBeenCalledWith('/api/repos/alpha/new-container', expect.objectContaining({
                    method: 'POST', body: JSON.stringify({branch: 'work/review', base: 'origin/unlisted'}),
                }))
                expect(dialog.isConnected).toBe(false)
            } else {
                getByRole(dialog, 'button', {name: 'Cancel'}).click()
                await flushPromises()
            }
        }
        push(contextMenus({commands: false}))
        await flushPromises()
        // Session history needs no command permission: the server keeps it beside the Global submenu.
        await wrapper.get('[aria-label="Actions for repository alpha"]').trigger('click')
        await flushPromises()
        expect(Array.from(document.querySelectorAll('[role="menuitem"]')).map(item => menuLabel(item))).toEqual(['Session history', 'Global'])
    })

    it('offers server global actions, Notifications queue, scoped Accounts data and Help with docs', async () => {
        setToken('tok')
        reloadSettings()
        const {wrapper, sockets} = await mountAt('/')
        const socket = sockets[0]
        socket.handlers.onConnectionChange?.(true)
        socket.handlers.onMessage({type: 'hello', v: PROTOCOL_VERSION, device_name: 'Phone', view_timeout_seconds: 70})
        socket.handlers.onMessage({type: 'action_menus', v: 17, disabled: false, global_actions: [
            ...globalMenuItems().filter(item => 'view' in item && ['settings', 'shortcuts', 'lock'].includes(item.view!)),
            {id: 'stop', label: 'Stop all…', section: '', danger: true, context: 'global'},
            {id: 'resume', label: 'Resume…', section: '', danger: false, context: 'global'},
            {id: 'accounts', label: 'Accounts', section: '', danger: false, view: 'accounts', context: 'global'},
            {id: 'queue', label: 'Notifications', section: '', danger: false, view: 'notifications', context: 'global'},
            {id: 'help', label: 'Help', section: '', danger: false, view: 'help', context: 'global'},
        ]})
        await flushPromises()
        const choose = async (label: string) => {
            await wrapper.get('button[aria-label="JailBee"]').trigger('click')
            await flushPromises()
            await wrapper.findAll('button').find(button => menuLabel(button.element) === label)!.trigger('click')
            await flushPromises()
            await flushPromises()
        }
        await choose('Resume…')
        const resume = socket.sent.filter(m => m.type === 'run_menu_item').at(-1)!
        expect(resume).toMatchObject({type: 'run_menu_item', item_id: 'resume'})
        socket.handlers.onMessage({type: 'action_rejected', v: PROTOCOL_VERSION, request_id: resume.request_id, reason: 'No containers to resume'})
        await choose('Stop all…')
        const stop = socket.sent.filter(m => m.type === 'run_menu_item').at(-1)!
        expect(stop).toMatchObject({type: 'run_menu_item', item_id: 'stop'})
        socket.handlers.onMessage({type: 'action_rejected', v: PROTOCOL_VERSION, request_id: stop.request_id, reason: 'No running containers'})
        await choose('Notifications')
        expect(wrapper.get(NOTIFICATIONS).text()).toContain('No running containers')
        await closeQueue(wrapper)
        await choose('Accounts')
        const request = socket.sent.filter(m => m.type === 'get_action_view').find(m => m.view === 'accounts')!
        expect(request).toMatchObject({view: 'accounts'})
        socket.handlers.onMessage({type: 'action_view', v: 19, request_id: request.request_id, rows: [{agent: 'claude', account: 'work@example.test', group: 'shared', state: 'live', repos: ['alpha'], containers: ['alpha-one'], quota: [{container: 'alpha-one', kind: 'quota', detail: 'Limit reached', resets_at: '2026-11-29T00:00:00Z'}]}], error: null, add: null})
        await flushPromises()
        const accounts = new DOMWrapper(getByRole(document.body, 'dialog', {name: 'Accounts'}))
        expect(accounts.text()).toContain('work@example.test')
        expect(accounts.text()).toContain('shared')
        expect(accounts.text()).toContain('alpha-one')
        expect(accounts.text()).toContain('Limit reached')
        expect(accounts.find('form').exists()).toBe(false)
        socket.handlers.onConnectionChange?.(false)
        await flushPromises()
        expect(accounts.text()).toContain('disconnected')
        expect(accounts.text()).not.toContain('work@example.test')
        socket.handlers.onConnectionChange?.(true)
        await flushPromises()
        const retry = socket.sent.filter(m => m.type === 'get_action_view').at(-1)!
        socket.handlers.onMessage({type: 'action_view', v: 19, request_id: retry.request_id, rows: [], error: 'Repository scope changed; refresh this view', add: null})
        await flushPromises()
        expect(accounts.text()).toContain('Repository scope changed')
        await wrapper.get('[aria-label="Close Accounts"]').trigger('click')
        await choose('Help')
        expect(getByRole(document.body, 'dialog', {name: 'Help'}).textContent).toContain('Keyboard shortcuts')
        expect(wrapper.find('a[href="https://jailbee.gisgro.io/docs/web-dashboard/"]').exists()).toBe(true)
        await wrapper.get('[aria-label="Close Help"]').trigger('click')
        socket.handlers.onMessage(contextMenus({commands: false}))
        await choose('Keyboard shortcuts')
        // Command controls are hidden, without removing the existing reader shortcut entry.
        expect(wrapper.find('[role="group"][aria-label="Actions"]').exists()).toBe(false)
    })

    it('lists the shared queue in the notification list, follows output in the log and forwards finished dismissals', async () => {
        setToken('tok')
        settings.displayProfile = 'normal'
        const {wrapper, sockets} = await mountAt('/')
        const socket = sockets[0]
        const push = socket.handlers.onMessage
        socket.handlers.onConnectionChange?.(true)
        push({type: 'action_menus', v: 16, disabled: false})
        push({type: 'action_state', v: 16, entries: [
            {entry_id: 1, argv: ['restart', 'alpha'], target: 'alpha', origin: 'Terminal dashboard', transport: 'none', state: 'running', finished: false, output: 'first\n'},
            {entry_id: 2, argv: ['stop', 'beta'], target: 'beta', origin: 'Boox', transport: 'web', state: 'failed', finished: true, output: 'failure\n'},
        ]})
        await flushPromises()
        expect(wrapper.get('button.quick-trigger').attributes('aria-label')).toBe('Quick settings, 1 running, 1 failed')
        await openQueue(wrapper)
        const queue = wrapper.get(NOTIFICATIONS)
        expect(queue.element.closest('[role="dialog"]')?.getAttribute('data-placement')).toBe('popover')
        expect(queue.text()).toContain('restart alpha')
        expect(queue.text()).toContain('stop beta')
        await chooseRowAction(queue, 'restart alpha', 'Show log')
        const log = wrapper.get('[role="dialog"][data-command-surface]')
        expect(log.text()).toContain('$ jb restart alpha')
        push({type: 'action_output', v: 16, outputs: [{entry_id: 1, offset: 6, text: 'second\n', reset: false}]})
        await flushPromises()
        expect(log.get('[aria-label="Output for $ jb restart alpha"]').text()).toBe('first\nsecond')
        await log.findAll('button').find(b => b.text() === 'Continue in background')!.trigger('click')
        await flushPromises()
        const failed = await openLog(wrapper, 'stop beta')
        expect(failed.text()).toContain('$ jb stop beta')
        await failed.findAll('button').find(b => b.text() === 'Close')!.trigger('click')
        await openQueue(wrapper)
        await wrapper.get('[aria-label="Dismiss stop beta"]').trigger('click')
        expect(socket.sent.at(-1)).toMatchObject({type: 'dismiss_notification', key: '["action","2"]'})
        // The dismissed entry is gone at once; a newly finished one is what Dismiss all archives.
        push({type: 'action_state', v: 16, entries: [{entry_id: 3, argv: ['git', 'pull', 'alpha'], target: 'alpha', origin: 'Boox', transport: 'web', state: 'done', finished: true}]})
        await flushPromises()
        await openQueue(wrapper)
        await wrapper.get('[aria-label="Dismiss all (1)"]').trigger('click')
        expect(socket.sent.at(-1)).toMatchObject({type: 'dismiss_notification', key: '["action","3"]'})
        // A full replay replaces the retained state atomically, not additively.
        push({type: 'action_state', v: 16, entries: []})
        await flushPromises()
        const emptied = wrapper.get(NOTIFICATIONS)
        expect(emptied.text()).toContain('No notifications.')
        expect(emptied.text()).not.toContain('restart alpha')
    })

    it('announces an action that fails in a polite live region', async () => {
        setToken('tok')
        settings.displayProfile = 'normal'
        const {wrapper, sockets} = await mountAt('/')
        const push = sockets[0].handlers.onMessage
        push({type: 'action_menus', v: 16, disabled: false})
        push({type: 'action_state', v: 16, entries: [{entry_id: 1, argv: ['restart', 'alpha'], target: 'alpha', origin: 'Boox', transport: 'web', state: 'running', finished: false}]})
        await flushPromises()
        push({type: 'action_state', v: 16, entries: [{entry_id: 1, argv: ['restart', 'alpha'], target: 'alpha', origin: 'Boox', transport: 'web', state: 'failed', finished: true, error: 'boom'}]})
        await flushPromises()
        expect(wrapper.get('[role="status"][aria-live="polite"].action-announcer').text()).toBe('restart alpha failed: boom')
    })

    it('returns focus to the menu button when the menu at its notifications closes', async () => {
        setToken('tok')
        settings.displayProfile = 'normal'
        const {wrapper, sockets} = await mountAt('/')
        const push = sockets[0].handlers.onMessage
        push({type: 'action_menus', v: 16, disabled: false})
        push({type: 'action_state', v: 16, entries: [{entry_id: 2, argv: ['stop', 'beta'], target: 'beta', origin: 'Boox', transport: 'web', state: 'failed', finished: true}]})
        await flushPromises()
        await openQueue(wrapper)
        expect(wrapper.get('[role="dialog"][aria-label="Quick settings"]').element.contains(document.activeElement)).toBe(true)
        await closeQueue(wrapper)
        await new Promise(resolve => setTimeout(resolve, 20))
        await flushPromises()
        expect(document.activeElement).toBe(wrapper.get('button.quick-trigger').element)
    })

    it('freezes e-ink log output until explicit update and records no completion notice', async () => {
        setToken('tok')
        settings.displayProfile = 'eink'
        const {wrapper, sockets, dashboard} = await mountAt('/')
        const socket = sockets[0]
        const push = socket.handlers.onMessage
        socket.handlers.onConnectionChange?.(true)
        push({type: 'action_menus', v: 16, disabled: false})
        dashboard.runMenuItem('restart')
        const request = socket.sent.find(m => m.type === 'run_menu_item')!
        push({type: 'action_started', v: 16, request_id: request.request_id, entry_id: 1})
        const entry = {entry_id: 1, argv: ['restart'], target: 'alpha', origin: 'Phone', transport: 'web' as const, state: 'running', finished: false, output: 'old\n'}
        push({type: 'action_state', v: 16, entries: [entry]})
        await flushPromises()
        const queue = await openLog(wrapper, 'restart')
        expect(queue.text()).toContain('$ jb restart')
        push({type: 'action_output', v: 16, outputs: [{entry_id: 1, offset: 4, text: 'new\n', reset: false}]})
        await flushPromises()
        expect(queue.get('pre').text()).toBe('old')
        const refresh = queue.findAll('button').find(b => b.text() === 'New output - update')!
        expect(refresh).toBeDefined()
        await refresh.trigger('click')
        expect(queue.get('pre').text()).toBe('old\nnew')
        // Finish metadata includes a fresh full output, but must not repaint it.
        push({type: 'action_state', v: 16, entries: [{...entry, state: 'done', finished: true, output: 'old\nnew\nlast\n'}]})
        await flushPromises()
        expect(queue.get('pre').text()).toBe('old\nnew')
        expect(dashboard.state.actionNotice).toBeNull()
        await queue.findAll('button').find(b => b.text() === 'Close')!.trigger('click')
        await flushPromises()
        expect((await openLog(wrapper, 'restart')).get('pre').text()).toBe('old\nnew')
        settings.displayProfile = 'normal'
    })

    it('does not duplicate output deltas and replaces truncated output after replay', async () => {
        setToken('tok')
        settings.displayProfile = 'normal'
        const {wrapper, sockets} = await mountAt('/')
        const push = sockets[0].handlers.onMessage
        push({type: 'action_menus', v: 16, disabled: false})
        const entry = {entry_id: 1, argv: ['logs'], target: 'alpha', origin: 'Boox', state: 'running', finished: false, output: 'start\n'}
        push({type: 'action_state', v: 16, entries: [entry]})
        await flushPromises()
        const queue = await openLog(wrapper, 'logs')
        const delta = {type: 'action_output' as const, v: 16, outputs: [{entry_id: 1, offset: 6, text: 'next\n', reset: false}]}
        push(delta)
        push(delta)
        await flushPromises()
        expect(queue.get('pre').text()).toBe('start\nnext')
        push({type: 'action_output', v: 16, outputs: [{entry_id: 1, offset: 0, text: '[earlier output dropped]\nlast\n', reset: true}]})
        await flushPromises()
        expect(queue.get('pre').text()).toBe('[earlier output dropped]\nlast')
        push({type: 'action_state', v: 16, entries: [{...entry, output: 'reconnected\n'}]})
        await flushPromises()
        expect(queue.get('pre').text()).toBe('reconnected')
        // A lost predecessor must request an authoritative replay, not silently
        // drop every subsequent delta forever.
        push({type: 'action_output', v: 16, outputs: [{entry_id: 1, offset: 90, text: 'gap\n', reset: false}]})
        expect(sockets[0].sent.at(-1)).toMatchObject({type: 'get_action_state'})
    })

    it('counts an awaiting observer entry as attention only and answers it from the queue', async () => {
        setToken('tok')
        settings.displayProfile = 'normal'
        const {wrapper, sockets} = await mountAt('/')
        const socket = sockets[0]
        socket.handlers.onMessage({type: 'action_menus', v: 16, disabled: false})
        socket.handlers.onMessage({type: 'action_state', v: 16, entries: [{entry_id: 9, argv: ['merge'], target: 'alpha', origin: 'Desktop', transport: 'web', state: 'awaiting', finished: false}]})
        socket.handlers.onMessage({type: 'action_questions', v: 16, questions: [{entry_id: 9, question_id: 1, can_answer: true, reason: null, show_now: false, prompt: {id: 1, kind: 'confirm', question: 'Merge now?', options: [], default: true}}]})
        await flushPromises()
        expect(wrapper.find('[aria-label="Command question"]').exists()).toBe(false)
        expect(wrapper.get('button.quick-trigger').attributes('aria-label')).toBe('Quick settings, 1 question waiting')
        await openQueue(wrapper)
        await chooseRowAction(wrapper, 'Merge now?', 'Answer')
        expect(wrapper.find(NOTIFICATIONS).exists()).toBe(false)
        await wrapper.get('[data-command-surface] form').trigger('submit')
        expect(socket.sent.at(-1)).toMatchObject({type: 'answer_question', entry_id: 9, question_id: 1, value: true})
        socket.handlers.onMessage({type: 'question_resolved', v: 16, entry_id: 9, question_id: 1, answered_by: 'terminal'})
        await flushPromises()
        expect(wrapper.find('[aria-label="Command question"]').exists()).toBe(false)
    })

    it.each([
        ['merge', 'alpha'], ['git', 'push', '--merge', 'alpha'], ['git', 'pull', 'alpha'], ['pr', 'push', 'alpha'],
    ])('opens local critical %j expanded with inline questions and continues in background', async (...argv) => {
        setToken('tok')
        settings.displayProfile = 'normal'
        const {wrapper, sockets, dashboard} = await mountAt('/')
        const socket = sockets[0]
        const push = socket.handlers.onMessage
        socket.handlers.onConnectionChange?.(true)
        push({type: 'action_menus', v: 16, disabled: false})
        const entry = {entry_id: 5, argv, target: 'alpha', origin: 'Phone', state: 'running', finished: false, output: 'Preparing\nfirst\nsecond\nthird\n'}
        // A shared entry alone never interrupts an observer.
        push({type: 'action_state', v: 16, entries: [entry]})
        await flushPromises()
        expect(wrapper.find('[role="dialog"][data-command-surface]').exists()).toBe(false)
        dashboard.runMenuItem('critical')
        const request = socket.sent.find(m => m.type === 'run_menu_item')!
        push({type: 'action_started', v: 16, request_id: request.request_id, entry_id: 5})
        dashboard.openToast(5)
        await flushPromises()
        const dialog = wrapper.get('[role="dialog"][data-command-surface]')
        expect(dialog.attributes('data-placement')).toBe('dialog')
        expect(dialog.get('pre').text()).toContain('Preparing')
        const question = {entry_id: 5, question_id: 1, can_answer: true, reason: null, show_now: true, prompt: {id: 1, kind: 'confirm' as const, question: 'Merge now?', options: [], default: true}}
        push({type: 'action_questions', v: 16, questions: [question]})
        await flushPromises()
        expect(dialog.text()).toContain('Merge now?')
        expect(wrapper.find('[aria-label="Command question"]').exists()).toBe(false)
        await dialog.get('form').trigger('submit')
        expect(socket.sent.at(-1)).toMatchObject({type: 'answer_question', entry_id: 5, value: true})
        push({type: 'question_resolved', v: 16, entry_id: 5, question_id: 1, answered_by: 'other'})
        await flushPromises()
        expect(dialog.find('form').exists()).toBe(false)
        expect(dialog.get('pre').text()).toContain('Preparing')
        push({type: 'action_questions', v: 16, questions: [{...question, question_id: 2, prompt: {...question.prompt, id: 2}}]})
        await flushPromises()
        await dialog.findAll('button').find(b => b.text() === 'Later')!.trigger('click')
        await flushPromises()
        expect(wrapper.find('[role="dialog"][data-command-surface]').exists()).toBe(false)
        expect(socket.sent.some(m => m.type === 'answer_question' && m.disposition === 'later')).toBe(true)
        expect(socket.sent.some(m => m.type === 'answer_question' && m.disposition === 'cancel')).toBe(false)
        dashboard.openToast(5)
        await flushPromises()
        expect(wrapper.get('[data-command-surface] pre').text()).toContain('Preparing')
    })

    it.each([
        ['git', 'diff', 'alpha'], ['mem', 'alpha'], ['job', 'log', '--follow', 'alpha'], ['service', 'logs', 'alpha', 'api'],
        ['snapshot', 'ls', 'alpha'], ['service', 'ls', 'alpha'], ['autostart', 'status', 'alpha'], ['orchestrate', 'show', 'alpha'],
    ])('opens local output %j expanded, streams retained chunks and freezes e-ink updates', async (...argv) => {
        setToken('tok')
        settings.displayProfile = 'eink'
        const {wrapper, sockets, dashboard} = await mountAt('/')
        const socket = sockets[0]
        const push = socket.handlers.onMessage
        socket.handlers.onConnectionChange?.(true)
        push({type: 'action_menus', v: 16, disabled: false})
        dashboard.runMenuItem('output')
        const request = socket.sent.find(m => m.type === 'run_menu_item')!
        // Acknowledgement before queue state is the usual network ordering.
        push({type: 'action_started', v: 16, request_id: request.request_id, entry_id: 6})
        const entry = {entry_id: 6, argv, target: 'alpha', origin: 'Phone', state: 'running', finished: false, output: 'first\nsecond\nthird\nfourth\n'}
        push({type: 'action_state', v: 16, entries: [entry]})
        dashboard.openToast(6)
        await flushPromises()
        const dialog = wrapper.get('[role="dialog"][data-command-surface]')
        expect(dialog.get('pre').text()).toContain('first')
        push({type: 'action_output', v: 16, outputs: [{entry_id: 6, offset: entry.output.length, text: 'next\n', reset: false}]})
        await flushPromises()
        expect(dialog.get('pre').text()).not.toContain('next')
        await dialog.findAll('button').find(b => b.text() === 'New output - update')!.trigger('click')
        expect(dialog.get('pre').text()).toContain('next')
        settings.displayProfile = 'normal'
        push({type: 'action_output', v: 16, outputs: [{entry_id: 6, offset: 'first\nsecond\nthird\nfourth\nnext\n'.length, text: 'live\n', reset: false}]})
        await flushPromises()
        expect(dialog.get('pre').text()).toContain('live')
        push({type: 'action_state', v: 16, entries: [{...entry, state: 'done', finished: true}]})
        await flushPromises()
    })

    it('renders ANSI chunks as safe token spans, strips controls and highlights diff lines', async () => {
        setToken('tok')
        settings.displayProfile = 'normal'
        const {wrapper, sockets, dashboard} = await mountAt('/')
        const socket = sockets[0]
        const push = socket.handlers.onMessage
        socket.handlers.onConnectionChange?.(true)
        push({type: 'action_menus', v: 16, disabled: false})
        dashboard.runMenuItem('diff')
        const request = socket.sent.find(m => m.type === 'run_menu_item')!
        push({type: 'action_started', v: 16, request_id: request.request_id, entry_id: 6})
        const start = '\u001b[31'
        push({type: 'action_state', v: 16, entries: [{entry_id: 6, argv: ['git', 'diff', 'alpha'], target: 'alpha', origin: 'Phone', state: 'running', finished: false, output: start}]})
        dashboard.openToast(6)
        await flushPromises()
        expect(wrapper.get('[role="dialog"][data-command-surface] pre').text()).toBe('')
        const chunk = 'm-old\u001b[0m\n\u001b[32m+<img src=x onerror=alert(1)>\u001b[0m\n@@ -1 +1 @@\n\u001b[999mplain\u001b[2J\u001b]8;;javascript:evil\u0007link\u001b]8;;\u001b\\\n\u001b[38;2;31;32;33mtruecolor stripped\u001b[0m'
        push({type: 'action_output', v: 16, outputs: [{entry_id: 6, offset: start.length, text: chunk, reset: false}]})
        await flushPromises()
        const output = wrapper.get('[role="dialog"][data-command-surface] pre')
        expect(output.text()).toBe('-old\n+<img src=x onerror=alert(1)>\n@@ -1 +1 @@\nplainlink\ntruecolor stripped')
        expect(output.get('.ui-output-red').text()).toBe('-old')
        expect(output.get('.ui-output-green').text()).toBe('+<img src=x onerror=alert(1)>')
        expect(output.get('.ui-output-removed').text()).toBe('-old')
        expect(output.get('.ui-output-added').text()).toContain('+<img')
        expect(output.get('.ui-output-hunk').text()).toContain('@@')
        expect(output.find('img').exists()).toBe(false)
        expect(output.find('a').exists()).toBe(false)
        expect(output.findAll('.ui-output-red')).toHaveLength(1)
    })

    it('renders historical outbox browse output as inert raw text', async () => {
        setToken('tok')
        settings.displayProfile = 'normal'
        const {wrapper, sockets, dashboard} = await mountAt('/')
        const socket = sockets[0]
        const push = socket.handlers.onMessage
        socket.handlers.onConnectionChange?.(true)
        push({type: 'action_menus', v: 16, disabled: false})
        dashboard.runMenuItem('outbox')
        const request = socket.sent.find(m => m.type === 'run_menu_item')!
        push({type: 'action_started', v: 16, request_id: request.request_id, entry_id: 6})
        const entry = {entry_id: 6, argv: ['outbox', 'browse', 'alpha'], target: 'alpha', origin: 'Phone', state: 'running', finished: false, output: '{'}
        push({type: 'action_state', v: 16, entries: [entry]})
        dashboard.openToast(6)
        await flushPromises()
        expect(wrapper.get('[role="dialog"][data-command-surface] pre').text()).toBe('{')
        const output = JSON.stringify({schema: 1, containers: [{name: 'alpha', available: true, proposals: [{id: 'issue/001.json', state: 'pending', actions: [{title: '<script>evil</script>'}]}, {id: 'pr/002.json', state: 'invalid', error: 'Invalid proposal', actions: []}]}]})
        push({type: 'action_state', v: 16, entries: [{...entry, output, finished: true, state: 'done'}]})
        await flushPromises()
        const raw = wrapper.get('[role="dialog"][data-command-surface] pre')
        expect(raw.text()).toBe(output)
        expect(raw.find('script').exists()).toBe(false)
        expect(wrapper.find('[aria-label="Outbox proposals"]').exists()).toBe(false)
        push({type: 'action_state', v: 16, entries: [{...entry, output: 'Permission denied', finished: true, state: 'failed'}]})
        await flushPromises()
        expect(wrapper.get('[role="dialog"][data-command-surface] pre').text()).toBe('Permission denied')
    })

    it('keeps deferred critical questions in the queue and closes output without cancelling the command', async () => {
        setToken('tok')
        settings.displayProfile = 'normal'
        const {wrapper, sockets, dashboard} = await mountAt('/')
        const socket = sockets[0]
        const push = socket.handlers.onMessage
        socket.handlers.onConnectionChange?.(true)
        push({type: 'hello', v: PROTOCOL_VERSION, device_name: 'Phone'})
        push({type: 'action_menus', v: 16, disabled: false})
        dashboard.runMenuItem('merge')
        const request = socket.sent.find(m => m.type === 'run_menu_item')!
        push({type: 'action_started', v: 16, request_id: request.request_id, entry_id: 7})
        push({type: 'action_state', v: 16, entries: [{entry_id: 7, argv: ['merge', 'alpha'], target: 'alpha', origin: 'Phone', state: 'awaiting', finished: false, output: 'Waiting'}]})
        dashboard.openToast(7)
        push({type: 'action_questions', v: 16, questions: [{entry_id: 7, question_id: 1, can_answer: true, reason: null, show_now: false, prompt: {id: 1, kind: 'confirm', question: 'Deferred?', options: []}}]})
        await flushPromises()
        expect(wrapper.get('[role="dialog"][data-command-surface]').find('form').exists()).toBe(false)
        await wrapper.get('[aria-label="Close action output"]').trigger('click')
        await flushPromises()
        expect(wrapper.find('[role="dialog"][data-command-surface]').exists()).toBe(false)
        expect(socket.sent.some(m => m.type === 'answer_question')).toBe(false)
        expect(socket.sent.at(-1)).toMatchObject({type: 'question_attention', overlay: 'none'})
        // Replayed metadata never reopens a backgrounded action.
        push({type: 'action_state', v: 16, entries: dashboard.state.actionEntries})
        await flushPromises()
        expect(wrapper.find('[role="dialog"][data-command-surface]').exists()).toBe(false)
    })

    it('closes a dismissed expanded action and still opens subsequent command questions', async () => {
        setToken('tok')
        settings.displayProfile = 'normal'
        const {wrapper, sockets, dashboard} = await mountAt('/')
        const socket = sockets[0]
        const push = socket.handlers.onMessage
        socket.handlers.onConnectionChange?.(true)
        push({type: 'action_menus', v: 16, disabled: false})
        dashboard.runMenuItem('diff')
        const request = socket.sent.find(m => m.type === 'run_menu_item')!
        push({type: 'action_started', v: 16, request_id: request.request_id, entry_id: 8})
        push({type: 'action_state', v: 16, entries: [{entry_id: 8, argv: ['git', 'diff', 'alpha'], target: 'alpha', origin: 'Phone', state: 'done', finished: true, output: 'diff'}]})
        dashboard.openToast(8)
        await flushPromises()
        expect(wrapper.find('[role="dialog"][data-command-surface]').exists()).toBe(true)
        push({type: 'action_state', v: 16, entries: []})
        await flushPromises()
        expect(wrapper.find('[role="dialog"][data-command-surface]').exists()).toBe(false)
        expect(dashboard.state.activeAction).toBeNull()
        expect(dashboard.state.expandedActions[8]).toBeUndefined()
        push({type: 'action_questions', v: 16, questions: [{entry_id: 9, question_id: 1, can_answer: true, reason: null, show_now: true, prompt: {id: 1, kind: 'text', question: 'Name?', options: []}}]})
        await flushPromises()
        expect(wrapper.get('[aria-label="Command question"]').text()).toContain('Name?')
    })

    it('preserves SGR emphasis and background tokens across output chunks and resets them', async () => {
        setToken('tok')
        settings.displayProfile = 'normal'
        const {wrapper, sockets, dashboard} = await mountAt('/')
        const socket = sockets[0]
        const push = socket.handlers.onMessage
        socket.handlers.onConnectionChange?.(true)
        push({type: 'action_menus', v: 16, disabled: false})
        dashboard.runMenuItem('logs')
        const request = socket.sent.find(m => m.type === 'run_menu_item')!
        push({type: 'action_started', v: 16, request_id: request.request_id, entry_id: 6})
        const entry = {entry_id: 6, argv: ['job', 'log', '--follow', 'alpha'], target: 'alpha', origin: 'Phone', state: 'running', finished: false, output: '\u001b[1;44;97mfirst'}
        push({type: 'action_state', v: 16, entries: [entry]})
        dashboard.openToast(6)
        await flushPromises()
        const output = wrapper.get('[role="dialog"][data-command-surface] pre')
        expect(output.get('.ui-output-bg-blue.ui-output-bold').text()).toBe('first')
        push({type: 'action_output', v: 16, outputs: [{entry_id: 6, offset: entry.output.length, text: ' second\u001b[22;49;39m plain', reset: false}]})
        await flushPromises()
        expect(output.get('.ui-output-bg-blue.ui-output-bold').text()).toBe('first second')
        expect(output.text()).toBe('first second plain')
        expect(output.findAll('.ui-output-bold')).toHaveLength(1)
    })

    it("moves the list cursor, not card focus, on the scoped repository page", async () => {
        setToken("tok")
        reloadSettings()
        settings.containerLayout = 'list'
        settings.containerFilter = 'all'
        const {wrapper, sockets} = await mountAt("/repos/alpha")
        const row = {agent: null, state: 'Running', phase: null, depth: 0, orchestrator: false, child_count: 0, child: null}
        sockets[0].handlers.onMessage({type: 'front_page', v: PROTOCOL_VERSION, view: {seq: 1, gathered_at: '', stale: false, stale_reason: null, columns: [{name: 'name', header: 'NAME'}],
            repos: [{prefix: 'alpha', containers: ['alpha-1', 'alpha-2'].map(name => ({...row, name, short_name: name, cells: [name]}))}]}})
        await flushPromises()
        // The card mover would take horizontal arrows too; the list leaves them alone.
        // The repository heading row is the first cursor row.
        for (const key of ['j', 'j', 'ArrowRight']) {
            ;(document.activeElement ?? document.body).dispatchEvent(new KeyboardEvent('keydown', {key, bubbles: true, cancelable: true}))
            await flushPromises()
        }
        expect(wrapper.get('tr.cursor').attributes('data-container')).toBe('alpha-1')
    })

    it("opens the dashboard socket on a deep link to a signed-in page", async () => {
        setToken("tok")
        const {sockets} = await mountAt("/repos/alpha")
        expect(sockets).toHaveLength(1)
        expect(sockets[0].started).toBe(true)
    })

    it("keeps the socket closed on the login page and opens it after signing in", async () => {
        const {router, sockets} = await mountAt("/login")
        expect(sockets).toHaveLength(0)
        setToken("tok")
        await router.push("/containers/alpha-1")
        await flushPromises()
        expect(sockets).toHaveLength(1)
        expect(sockets[0].started).toBe(true)
    })

    it("closes the socket when leaving for the login page", async () => {
        setToken("tok")
        const {router, sockets} = await mountAt("/")
        await router.push("/login")
        await flushPromises()
        expect(sockets[0].started).toBe(false)
    })

    it("opens the setup view when the socket says the server is in setup mode", async () => {
        setToken("tok")
        const {router, sockets} = await mountAt("/repos/alpha")
        sockets[0].handlers.onSetupMode?.()
        await flushPromises()
        expect(router.currentRoute.value.name).toBe("setup")
        expect(sockets[0].started).toBe(false)
    })

    it("sends the user to login when the socket says the session is gone", async () => {
        setToken("tok")
        const {router, sockets} = await mountAt("/repos/alpha")
        sockets[0].handlers.onUnauthorized()
        await flushPromises()
        expect(router.currentRoute.value.name).toBe("login")
    })

    describe("setup view", () => {
        afterEach(() => {
            vi.useRealTimers()
        })

        async function setupTab(modes: string[], path = "/login") {
            vi.useFakeTimers()
            const fetchMock = vi.fn(async () => Response.json({mode: modes.shift() ?? "dashboard"}))
            vi.stubGlobal("fetch", fetchMock)
            const {dashboard, sockets} = harness()
            const router = createAppRouter(createMemoryHistory())
            await router.push(path)
            const wrapper = mount(App, {global: {plugins: [router], provide: {[DASHBOARD]: dashboard}}})
            await flushPromises()
            return {router, wrapper, fetchMock, sockets}
        }

        it("polls while visible and leaves for login once setup mode ends", async () => {
            const {router, wrapper} = await setupTab(["setup", "setup", "setup"])
            expect(router.currentRoute.value.name).toBe("setup")

            await vi.advanceTimersByTimeAsync(2_000)
            expect(router.currentRoute.value.name).toBe("setup")
            await vi.advanceTimersByTimeAsync(2_000)
            await flushPromises()

            expect(router.currentRoute.value.name).toBe("login")
            wrapper.unmount()
        })

        it("does not poll while the page is hidden", async () => {
            const {router, wrapper, fetchMock} = await setupTab(["setup"])
            vi.spyOn(document, "hidden", "get").mockReturnValue(true)
            const before = fetchMock.mock.calls.length

            await vi.advanceTimersByTimeAsync(6_000)

            expect(fetchMock.mock.calls.length).toBe(before)
            expect(router.currentRoute.value.name).toBe("setup")
            wrapper.unmount()
        })

        it("leaves setup for the front page when a session token is stored", async () => {
            setToken("tok")
            const {router, wrapper} = await setupTab(["setup", "setup"])
            takeResumePath()
            expect(router.currentRoute.value.name).toBe("setup")

            await vi.advanceTimersByTimeAsync(2_000)
            await flushPromises()

            expect(router.currentRoute.value.name).toBe("front")
            wrapper.unmount()
        })

        it("returns a signed-in tab to the route it was sent to setup from", async () => {
            setToken("tok")
            const {router, wrapper, sockets} = await setupTab(["dashboard"], "/repos/alpha")
            expect(router.currentRoute.value.name).toBe("repo")
            sockets[0].handlers.onSetupMode?.()
            await flushPromises()
            expect(router.currentRoute.value.name).toBe("setup")

            await vi.advanceTimersByTimeAsync(2_000)
            await flushPromises()

            expect(router.currentRoute.value.fullPath).toBe("/repos/alpha")
            wrapper.unmount()
        })

        it("does not reopen a device link that was open during setup", async () => {
            setToken("tok")
            const {router, wrapper} = await setupTab(["setup", "setup"], "/login?link=x")
            expect(router.currentRoute.value.name).toBe("setup")

            await vi.advanceTimersByTimeAsync(2_000)
            await flushPromises()

            expect(router.currentRoute.value.fullPath).toBe("/")
            wrapper.unmount()
        })

        it("does not resume an old route after setup was left by hand", async () => {
            setToken("tok")
            const {router, wrapper, sockets} = await setupTab(["dashboard"], "/repos/alpha")
            sockets[0].handlers.onSetupMode?.()
            await flushPromises()
            expect(router.currentRoute.value.name).toBe("setup")
            // Left by hand (Back / typed URL) while the server is in dashboard mode.
            await router.push("/login")
            await flushPromises()
            expect(router.currentRoute.value.name).toBe("login")

            // A later setup episode, entered from the login poll.
            vi.stubGlobal("fetch", vi.fn(async () => Response.json({mode: "setup"})))
            await vi.advanceTimersByTimeAsync(2_000)
            await flushPromises()
            expect(router.currentRoute.value.name).toBe("setup")
            vi.stubGlobal("fetch", vi.fn(async () => Response.json({mode: "dashboard"})))
            await vi.advanceTimersByTimeAsync(2_000)
            await flushPromises()

            expect(router.currentRoute.value.fullPath).toBe("/")
            wrapper.unmount()
        })

        it("does not poll the mode on a signed-in page", async () => {
            setToken("tok")
            const {wrapper, fetchMock} = await setupTab(["dashboard"], "/repos/alpha")
            const modeCalls = () =>
                (fetchMock.mock.calls as unknown[][]).filter(([url]) => String(url).includes("/api/mode")).length
            const before = modeCalls()

            await vi.advanceTimersByTimeAsync(6_000)
            document.dispatchEvent(new Event("visibilitychange"))
            window.dispatchEvent(new Event("online"))
            await flushPromises()

            expect(modeCalls()).toBe(before)
            wrapper.unmount()
        })
    })
})
