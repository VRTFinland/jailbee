import {config, flushPromises, mount} from "@vue/test-utils"
config.global.stubs.DialogPortal = {template: '<slot />'}
import {beforeEach, describe, expect, it, vi} from "vitest"
import {settings, updateSettings} from "../settings"
import {createMemoryHistory} from "vue-router"
import {setToken} from "../api"
import {createAppRouter} from "../router"
import {withDashboardMode} from "../test-http"
import ContainerView from "./ContainerView.vue"
import userEvent from "@testing-library/user-event"
import {getByRole} from "@testing-library/dom"
import {DASHBOARD, Dashboard} from "../dashboard"
import {PROTOCOL_VERSION} from "../protocol"
import type {SocketHandlers} from "../socket"
import {orchestrationView, MENU_SECTIONS} from "../test-fixtures"
import samples from "../test-data/protocol-samples.json"
import type {FrontPageView} from "../protocol"

function jsonResponse(status: number, body: unknown): Response {
    return new Response(JSON.stringify(body), {
        status,
        headers: {"Content-Type": "application/json"},
    })
}

const liveList = {
    container: "alpha-1",
    repo: "alpha",
    sessions: [
        {
            session_id: "s-live",
            agent: "claude",
            live: true,
            title: "Fix the login bug",
            last_activity: "2026-11-01T10:05:00Z",
            models: ["claude-opus-4"],
        },
    ],
}

const historyList = {
    ...liveList,
    total: 1,
    limit: 20,
    offset: 0,
    sessions: [
        {
            session_id: "s-past",
            agent: "claude",
            live: false,
            title: "Claude session",
            last_activity: null,
            models: [],
        },
    ],
}

/** A fetch that answers the live and the history request with these bodies. */
function serve(live: unknown = liveList, history: unknown = historyList, status = 200) {
    return vi.fn<typeof fetch>((input) => Promise.resolve(
        jsonResponse(status, String(input).includes("/sessions/history?") ? history : live),
    ))
}

async function mountContainer(fetchMock: ReturnType<typeof vi.fn<typeof fetch>>, dashboard?: Dashboard, name = "alpha-1", from = "/") {
    setToken("tok")
    vi.stubGlobal("fetch", withDashboardMode(fetchMock))
    const router = createAppRouter(createMemoryHistory())
    await router.push(from)
    await router.push(`/containers/${name}`)
    await router.isReady()
    const wrapper = mount(ContainerView, {global: {plugins: [router], provide: dashboard ? {[DASHBOARD]: dashboard} : {}}})
    await flushPromises()
    return {wrapper, router}
}

describe("ContainerView files", () => {
    it("opens files at the repository root", async () => {
        const dashboard = new Dashboard(() => ({start() {}, stop() {}, send() {}}))
        dashboard.state.fileRoots = [{name: "alpha-1", path: "/home/dev/repo", state: "Running"}]
        const {wrapper, router} = await mountContainer(serve(), dashboard)
        expect(wrapper.find('.new-session button[title="Browse files"]').exists()).toBe(true)
        await wrapper.get('button[title="Browse files"]').trigger("click")
        await flushPromises()
        expect(router.currentRoute.value.path).toBe("/containers/alpha-1/files/home/dev/repo")
        wrapper.unmount()
    })
})

it('closes what starts a session with the reason while the state is not current', async () => {
    let handlers!: SocketHandlers
    const dashboard = new Dashboard(h => { handlers = h; return {start() {}, stop() {}, send() {}} })
    dashboard.start()
    handlers.onConnectionChange?.(true)
    handlers.onMessage({type: 'front_page', v: PROTOCOL_VERSION, view: orchestrationView()})
    const offered = {effective: 'claude', agents: ['codex'], resumable: ['claude']}
    const {wrapper} = await mountContainer(serve({...liveList, new_session: offered}, {...historyList, new_session: offered}), dashboard, 'alpha-orch')
    await wrapper.get('[role="switch"]').trigger('click')
    await flushPromises()
    const names = [/^New session(?! with)/, 'New session with another agent', 'Resume Claude session']
    const buttons = () => names.map(name => getByRole<HTMLButtonElement>(wrapper.element as HTMLElement, 'button', {name}))
    expect(buttons().map(button => button.disabled)).toEqual([false, false, false])
    handlers.onConnectionChange?.(false)
    await flushPromises()
    expect(buttons().map(button => [button.disabled, button.title])).toEqual(Array(3).fill([true, 'Unavailable: not connected to the server']))
    wrapper.unmount()
})

it('shows the container card and live details inline', async () => {
    let handlers!: SocketHandlers
    const sent: import('../protocol').ClientMessage[] = []
    const dashboard = new Dashboard(h => { handlers = h; return {start() {}, stop() {}, send(m) { sent.push(m) }} })
    dashboard.start()
    handlers.onConnectionChange?.(true)
    dashboard.state.view = orchestrationView()
    const {wrapper} = await mountContainer(serve(), dashboard, 'alpha-orch')
    const request = sent.find(m => m.type === 'container_details')!
    expect(request).toBeTruthy()
    handlers.onMessage({type: 'container_details', v: PROTOCOL_VERSION, request_id: request.request_id,
        details: {name: 'alpha-orch', card: {sessions: [{agent: 'claude', state: 'waiting', activity_age_seconds: 120, latest_task: 'Review migration'}], cpu: {percent: 12, limit_cores: null, load_level: 'ok'}, memory: {used_bytes: 1024, limit_bytes: null, load_level: 'ok'}, git: {ahead: 1, behind: 0}, pr: {number: 42, state: 'open'}, inbox_unread: 2, warnings: [{kind: 'conflict', label: 'Conflict'}], network: 'strict'}, history: [], uptime_seconds: 90, base_image: 'Ubuntu', mode: 'clone'}})
    await flushPromises()
    expect(wrapper.find('[data-container="alpha-orch"]').exists()).toBe(true)
    const disclosure = wrapper.findAll('button').find(button => button.text().startsWith('Details'))!
    expect(disclosure.attributes('aria-expanded')).toBe('false')
    expect(disclosure.text()).toContain('unknown exceptions · Uptime 1m · Tokens unknown')
    expect(wrapper.text()).not.toContain('CPU')
    expect(wrapper.text()).toContain('Conflict')
    await disclosure.trigger('click')
    expect(wrapper.text()).toContain('PR #42')
    expect(wrapper.text()).toContain('CPU')
    expect(wrapper.find('[data-container-panel]').exists()).toBe(false)
    const body = () => wrapper.get('.page')
    for (const text of ['Review migration', 'MEM', 'PR #42', 'Inbox: 2 unread', 'Conflict', 'Mode: clone', 'Base image: Ubuntu']) {
        expect(body().text()).toContain(text)
    }
    const requests = sent.filter(message => message.type === 'container_details').length
    handlers.onMessage({type: 'card_settings', v: PROTOCOL_VERSION, fields: [], popup: ['metadata']})
    await flushPromises()
    expect(body().text()).toContain('Ubuntu')
    expect(body().text()).not.toContain('Agent sessions')
    expect(body().text()).not.toContain('CPU')
    expect(body().text()).toContain('Inbox: 2 unread')
    expect(body().text()).toContain('Conflict')
    expect(body().text()).not.toContain('Network: strict')
    await disclosure.trigger('click')
    expect(disclosure.attributes('aria-expanded')).toBe('false')
    expect(wrapper.get('[data-section="attention"]').text()).toContain('Conflict')
    expect(disclosure.text()).toContain('unknown exceptions · Uptime 1m · Tokens unknown')
    await disclosure.trigger('click')
    handlers.onMessage({type: 'card_settings', v: PROTOCOL_VERSION, fields: [], popup: null})
    await flushPromises()
    expect(body().text()).toContain('Review migration')
    expect(body().text()).not.toContain('Network: strict')
    expect(sent.filter(message => message.type === 'container_details')).toHaveLength(requests)
    wrapper.unmount()
    dashboard.stop()
})

it('keeps the session on one line and the complete title in its tooltip', async () => {
    const title = 'Investigate the long running session with several detailed follow-up questions'
    const {wrapper} = await mountContainer(serve({...liveList, sessions: [{...liveList.sessions[0], title}]}))
    expect(wrapper.get('li.session .title').attributes('title')).toBe(title)
    expect(wrapper.get('li.session').classes()).toContain('one-line')
    expect(wrapper.get('li.session').classes()).not.toContain('wrap')
    wrapper.unmount()
})

describe("ContainerView", () => {
    it("includes the known repository between the root and container", async () => {
        const {wrapper} = await mountContainer(serve())
        expect(wrapper.findAll('nav[aria-label="Breadcrumb"] a').map(link => [link.text(), link.attributes('href')])).toEqual([
            ["alpha", "/repos/alpha"],
        ])
        wrapper.unmount()
    })
    // Existing history cases explicitly choose the all-sessions preference.
    beforeEach(() => updateSettings({liveSessionsOnly: false}))

    it("filters to live sessions for this visit without changing the saved default", async () => {
        updateSettings({liveSessionsOnly: true})
        const {wrapper, router} = await mountContainer(serve())
        expect(wrapper.findAll("li.session")).toHaveLength(1)
        expect(wrapper.find('input[type="search"]').exists()).toBe(false)
        expect(wrapper.find('nav[aria-label="Earlier sessions"]').exists()).toBe(false)
        const toggle = wrapper.get('[role="switch"]')
        const label = wrapper.get("label.session-filter")
        expect(toggle.attributes("aria-label")).toBe(label.text())
        expect(label.text()).toBe("Live only")
        expect(toggle.attributes("aria-checked")).toBe("true")
        await toggle.trigger("click")
        await flushPromises()
        expect(wrapper.findAll("li.session")).toHaveLength(2)
        expect(toggle.attributes("aria-label")).toBe(label.text())
        expect(label.text()).toBe("Live only")
        expect(toggle.attributes("aria-checked")).toBe("false")
        expect(settings.liveSessionsOnly).toBe(true)
        expect(router.currentRoute.value.name).toBe("container")
        wrapper.unmount()
    })

    it("offers all sessions in the no-live empty state", async () => {
        updateSettings({liveSessionsOnly: true})
        const {wrapper} = await mountContainer(serve({...liveList, sessions: []}))
        expect(wrapper.text()).toContain("No live sessions")
        await wrapper.findAll("button").find(button => button.text() === "Show all sessions")!.trigger("click")
        await flushPromises()
        expect(wrapper.text()).toContain("Claude session")
        wrapper.unmount()
    })

    it("does not say that no session is live when the agents could not be read", async () => {
        updateSettings({liveSessionsOnly: true})
        const dashboard = new Dashboard(() => ({start() {}, stop() {}, send() {}}))
        const view = orchestrationView()
        const row = view.repos.flatMap(repo => repo.containers).find(row => row.name === "alpha-orch")!
        row.card = {...row.card!, sessions: [], sessions_known: false}
        dashboard.state.view = view
        const {wrapper} = await mountContainer(serve({...liveList, sessions: []}), dashboard, "alpha-orch")
        expect(wrapper.text()).not.toContain("No live sessions")
        expect(wrapper.text()).toContain("Live sessions unknown")
        wrapper.unmount()
    })

    it.each([0, 1, 2])("never opens a live session on its own, whatever an old stored setting says (%i)", async count => {
        localStorage.setItem("jailbee.openOnlyLiveSession", "1")
        updateSettings({liveSessionsOnly: true})
        const {wrapper, router} = await mountContainer(serve({...liveList,
            sessions: Array.from({length: count}, (_, i) => ({...liveList.sessions[0], session_id: `live-${i}`})),
        }))
        expect(router.currentRoute.value.name).toBe("container")
        expect(wrapper.findAll("li.session")).toHaveLength(count)
        wrapper.unmount()
    })

    it("uses the saved filter again when visiting another container", async () => {
        updateSettings({liveSessionsOnly: true})
        const {wrapper, router} = await mountContainer(serve())
        await wrapper.get('[role="switch"][aria-label="Live only"]').trigger("click")
        await router.push("/containers/alpha-2")
        await flushPromises()
        expect(wrapper.get('[role="switch"][aria-label="Live only"]').attributes("aria-checked")).toBe("true")
        wrapper.unmount()
    })

    it("ignores a late response after leaving for another container", async () => {
        updateSettings({liveSessionsOnly: true})
        let answerAlpha!: (response: Response) => void
        const fetchMock = vi.fn<typeof fetch>(input => {
            if (input === "/api/containers/alpha-1/sessions") {
                return new Promise<Response>(resolve => {answerAlpha = resolve})
            }
            return Promise.resolve(jsonResponse(200, {...liveList, container: "alpha-2", sessions: []}))
        })
        const {wrapper, router} = await mountContainer(fetchMock)
        await router.push("/containers/alpha-2")
        await flushPromises()
        expect(fetchMock.mock.calls.map(call => call[0])).toEqual([
            "/api/containers/alpha-1/sessions", "/api/containers/alpha-2/sessions",
        ])
        answerAlpha(jsonResponse(200, liveList))
        await flushPromises()
        expect(router.currentRoute.value.path).toBe("/containers/alpha-2")
        expect(wrapper.findAll("li.session")).toHaveLength(0)
        expect(wrapper.text()).toContain("No live sessions")
        wrapper.unmount()
    })

    it("marks a live session with a vector and words while keeping history unmarked", async () => {
        const {wrapper} = await mountContainer(serve())
        const rows = wrapper.findAll("li.session")
        expect(rows[0].text()).toContain("live")
        expect(rows[0].get("a").attributes("aria-label")).toContain("Fix the login bug live claude")
        expect(rows[0].get("a").attributes("aria-label")).toContain("claude-opus-4")
        expect(rows[0].find("svg path").exists()).toBe(true)
        expect(rows[1].text()).not.toContain("live")
        expect(wrapper.get('input[type="search"]').attributes("aria-labelledby")).toBeDefined()
        wrapper.unmount()
    })

    it("pages earlier sessions on the server and leaves live sessions on top", async () => {
        const fetchMock = vi.fn<typeof fetch>((input) => {
            const url = new URL(String(input), "http://localhost")
            const offset = Number(url.searchParams.get("offset"))
            return Promise.resolve(jsonResponse(200, url.pathname.endsWith("/history")
                ? {...historyList, total: 21, limit: 20, offset, sessions: [{...historyList.sessions[0], title: offset ? "Older page" : "Newest page"}]}
                : liveList))
        })
        const {wrapper} = await mountContainer(fetchMock)
        expect(wrapper.text()).toContain("Page 1 of 2")
        expect(wrapper.get('button[aria-label="Previous earlier sessions"]').attributes("disabled")).toBeDefined()
        expect(wrapper.get('button[aria-label="Previous earlier sessions"]').text()).toBe('')
        expect(wrapper.get('button[aria-label="Next earlier sessions"]').text()).toBe('')
        await wrapper.get('button[aria-label="Next earlier sessions"]').trigger("click")
        await flushPromises()
        expect(String(fetchMock.mock.calls.at(-1)![0])).toContain("limit=20&offset=20")
        expect(wrapper.text()).toContain("Page 2 of 2")
        expect(wrapper.findAll("li.session")[0].text()).toContain("Fix the login bug")
        expect(wrapper.text()).toContain("Older page")
        expect(wrapper.text()).not.toContain("Newest page")
        expect(wrapper.get('button[aria-label="Next earlier sessions"]').attributes("disabled")).toBeDefined()
        await wrapper.get('button[aria-label="Previous earlier sessions"]').trigger("click")
        await flushPromises()
        expect(wrapper.text()).toContain("Newest page")
        expect(fetchMock.mock.calls.filter(call => String(call[0]).endsWith("/sessions"))).toHaveLength(1)
        wrapper.unmount()
    })

    it.each([21, 0])("clamps and refetches when history shrinks to %i sessions", async (remaining) => {
        let total = 41
        let holdLast: (r: Response) => void = () => {}
        const fetchMock = vi.fn<typeof fetch>((input) => {
            const url = new URL(String(input), "http://localhost")
            if (!url.pathname.endsWith("/history")) return Promise.resolve(jsonResponse(200, {...liveList, sessions: []}))
            const offset = Number(url.searchParams.get("offset"))
            if (offset === 40) return new Promise<Response>(resolve => {holdLast = resolve})
            return Promise.resolve(jsonResponse(200, {...historyList, total, offset,
                sessions: total ? [{...historyList.sessions[0], title: offset ? "Last remaining page" : "Newest page"}] : []}))
        })
        const {wrapper} = await mountContainer(fetchMock)
        await wrapper.get('button[aria-label="Next earlier sessions"]').trigger("click")
        await flushPromises()
        await wrapper.get('button[aria-label="Next earlier sessions"]').trigger("click")
        await flushPromises()
        total = remaining
        holdLast(jsonResponse(200, {...historyList, total, offset: 40, sessions: []}))
        await flushPromises()
        expect(String(fetchMock.mock.calls.at(-1)![0])).toContain(`offset=${remaining ? 20 : 0}`)
        expect(wrapper.text()).toContain(remaining ? "Page 2 of 2" : "Page 1 of 1")
        if (remaining) {
            expect(wrapper.text()).toContain("Last remaining page")
            expect(wrapper.text()).not.toContain("No sessions.")
        } else expect(wrapper.text()).toContain("No sessions.")
        expect(wrapper.get('button[aria-label="Next earlier sessions"]').attributes("disabled")).toBeDefined()
        wrapper.unmount()
    })

    it("debounces server search, resets the history page and shows no matches without hiding live sessions", async () => {
        const fetchMock = vi.fn<typeof fetch>((input) => {
            const url = new URL(String(input), "http://localhost")
            const searching = url.searchParams.has("q")
            return Promise.resolve(jsonResponse(200, url.pathname.endsWith("/history")
                ? {...historyList, total: searching ? 0 : 21, sessions: searching ? [] : historyList.sessions}
                : liveList))
        })
        const {wrapper} = await mountContainer(fetchMock)
        await wrapper.get('button[aria-label="Next earlier sessions"]').trigger("click")
        await flushPromises()
        const calls = fetchMock.mock.calls.length
        vi.useFakeTimers()
        try {
            const search = wrapper.get('input[type="search"]')
            await search.setValue("no")
            await vi.advanceTimersByTimeAsync(200)
            await search.setValue("no & matches")
            await vi.advanceTimersByTimeAsync(299)
            expect(fetchMock).toHaveBeenCalledTimes(calls)
            await vi.advanceTimersByTimeAsync(1)
            await flushPromises()
            const url = new URL(String(fetchMock.mock.calls.at(-1)![0]), "http://localhost")
            expect(url.searchParams.get("q")).toBe("no & matches")
            expect(url.searchParams.get("offset")).toBe("0")
            expect(fetchMock).toHaveBeenCalledTimes(calls + 1)
            expect(wrapper.text()).toContain("No matches")
            expect(wrapper.text()).toContain("Page 1 of 1")
            expect(wrapper.findAll("li.session")).toHaveLength(1)
            expect(wrapper.text()).toContain("Fix the login bug")
            await search.setValue("")
            await vi.advanceTimersByTimeAsync(300)
            await flushPromises()
            expect(wrapper.text()).not.toContain("No matches")
            expect(wrapper.findAll("li.session")).toHaveLength(2)
        } finally {
            wrapper.unmount()
            vi.useRealTimers()
        }
    })

    it("ignores an old search response after the search is cleared", async () => {
        let answerSearch: (r: Response) => void = () => {}
        const fetchMock = vi.fn<typeof fetch>((input) => String(input).includes("q=old")
            ? new Promise<Response>(resolve => { answerSearch = resolve })
            : serve()(input))
        const {wrapper} = await mountContainer(fetchMock)
        vi.useFakeTimers()
        try {
            const search = wrapper.get('input[type="search"]')
            await search.setValue("old")
            await vi.advanceTimersByTimeAsync(300)
            expect(wrapper.text()).toContain("Loading earlier sessions")
            await search.setValue("")
            await vi.advanceTimersByTimeAsync(300)
            await flushPromises()
            answerSearch(jsonResponse(200, {...historyList, total: 0, sessions: []}))
            await flushPromises()
            expect(wrapper.findAll("li.session")).toHaveLength(2)
            expect(wrapper.text()).not.toContain("No matches")
        } finally {
            wrapper.unmount()
            vi.useRealTimers()
        }
    })

    it("resets search and pagination when navigating to another container", async () => {
        const fetchMock = serve(liveList, {...historyList, total: 21})
        const {wrapper, router} = await mountContainer(fetchMock)
        await wrapper.get('button[aria-label="Next earlier sessions"]').trigger("click")
        await flushPromises()
        vi.useFakeTimers()
        try {
            await wrapper.get('input[type="search"]').setValue("unfinished")
            await router.push("/containers/alpha-2")
            await flushPromises()
            await vi.advanceTimersByTimeAsync(300)
            await flushPromises()
            expect((wrapper.get('input[type="search"]').element as HTMLInputElement).value).toBe("")
            expect(String(fetchMock.mock.calls.at(-1)![0])).toBe("/api/containers/alpha-2/sessions/history?limit=20&offset=0")
            expect(wrapper.text()).toContain("Page 1 of 2")
        } finally {
            wrapper.unmount()
            vi.useRealTimers()
        }
    })

    it("runs each child's own action from its card", async () => {
        const dashboard = new Dashboard(() => ({start() {}, stop() {}, send() {}}))
        dashboard.state.view = orchestrationView()
        dashboard.state.actionMenus = Object.fromEntries(['alpha-task-a', 'alpha-task-b'].map(name => [name, [{id: `restart-${name}`, label: 'Restart', section: '', danger: false}]]))
        const run = vi.spyOn(dashboard, 'runMenuItem').mockImplementation(() => {})
        const {wrapper} = await mountContainer(serve(), dashboard, 'alpha-orch')
        try {
            for (const name of ['alpha-task-a', 'alpha-task-b']) {
                await wrapper.get(`.children [data-container="${name}"] button[aria-label^="Actions for"]`).trigger('click')
                await flushPromises()
                const action = document.querySelector<HTMLElement>('[role="menuitem"]')!
                expect(action.textContent).toContain('Restart')
                action.click()
                await flushPromises()
                expect(run).toHaveBeenLastCalledWith(`restart-${name}`)
                expect(document.querySelector('[role="menu"]')).toBeNull()
            }
            expect(run).toHaveBeenCalledTimes(2)
        } finally { wrapper.unmount() }
    })

    it("links an orchestrator's children and updates the list live", async () => {
        const dashboard = new Dashboard(() => ({start() {}, stop() {}, send() {}}))
        dashboard.state.view = orchestrationView()
        dashboard.state.actionMenus = {'alpha-task-a': [{id: 'files', label: 'Files', section: '', danger: false}]}
        const {wrapper} = await mountContainer(serve(), dashboard, "alpha-orch")
        expect(wrapper.get(".children > button").text()).toBe("Children (2)")
        expect(wrapper.get(".children > button").attributes('aria-expanded')).toBe('true')
        const cards = wrapper.findAll('.children [data-container]')
        expect(cards.map(card => card.attributes('data-container'))).toEqual(['alpha-task-a', 'alpha-task-b'])
        expect(cards[0]!.get('a[aria-label="task-a"]').attributes('href')).toBe('/containers/alpha-task-a')
        expect(cards[0]!.find('button[aria-label="Actions for task-a"]').exists()).toBe(true)
        expect(wrapper.findAll('.children .child').map(child => child.get('.child-facts').text())).toEqual(['State: working · Runner: codex/opus', 'State: done'])
        dashboard.state.view = {...orchestrationView(), repos: [{prefix: "alpha", containers: []}]}
        await flushPromises()
        expect(wrapper.findAll(".children a")).toHaveLength(0)
    })

    it("opens children when navigating between parents with equal child counts", async () => {
        const dashboard = new Dashboard(() => ({start() {}, stop() {}, send() {}}))
        const view = orchestrationView()
        const [parent, a, b] = view.repos[0].containers
        view.repos[0].containers.push({...parent, name: 'other-orch'},
            {...a, name: 'other-a', child: {...a.child!, orchestrator: 'other-orch'}},
            {...b, name: 'other-b', child: {...b.child!, orchestrator: 'other-orch'}})
        dashboard.state.view = view
        const {wrapper, router} = await mountContainer(serve(), dashboard, 'alpha-orch')
        await wrapper.get('.children > button').trigger('click')
        expect(wrapper.get('.children > button').attributes('aria-expanded')).toBe('false')
        await router.push('/containers/other-orch')
        await flushPromises()
        expect(wrapper.get('.children > button').attributes('aria-expanded')).toBe('true')
        expect(wrapper.findAll('.children [data-container]').map(card => card.attributes('data-container'))).toEqual(['other-a', 'other-b'])
        wrapper.unmount()
    })

    it("links a child back to its orchestrator, even when that row is absent", async () => {
        const dashboard = new Dashboard(() => ({start() {}, stop() {}, send() {}}))
        const view = orchestrationView()
        view.repos[0].containers.shift()
        dashboard.state.view = view
        const {wrapper} = await mountContainer(serve(), dashboard, "alpha-task-a")
        expect(wrapper.get(".parent a").attributes("href")).toBe("/containers/alpha-orch")
        expect(wrapper.get(".parent").text()).toContain("Child of orch · working · codex/opus")
        expect(wrapper.get(".parent").text()).toContain("orchestrator not listed")
    })

    it("finds an orchestrator and its children across repositories", async () => {
        const dashboard = new Dashboard(() => ({start() {}, stop() {}, send() {}}))
        const view = orchestrationView()
        const [orch, taskA] = view.repos[0].containers
        taskA.name = "beta-task"
        taskA.cells = ["task"]
        view.repos = [{prefix: "alpha", containers: [orch]}, {prefix: "beta", containers: [taskA]}]
        dashboard.state.view = view
        const parent = (await mountContainer(serve(), dashboard, "alpha-orch")).wrapper
        expect(parent.get(".children > button").text()).toBe("Children (1)")
        expect(parent.get(".children a").attributes("href")).toBe("/containers/beta-task")
        const child = (await mountContainer(serve(), dashboard, "beta-task")).wrapper
        expect(child.get(".parent a").attributes("href")).toBe("/containers/alpha-orch")
        expect(child.get(".parent").text()).not.toContain("orchestrator not listed")
        dashboard.state.view = {...view, repos: [view.repos[1]]}
        await flushPromises()
        expect(child.get(".parent").text()).toContain("orchestrator not listed")
    })

    it("loads the selected child's sessions when following a relationship link", async () => {
        const dashboard = new Dashboard(() => ({start() {}, stop() {}, send() {}}))
        dashboard.state.view = orchestrationView()
        const fetchMock = serve()
        const {wrapper} = await mountContainer(fetchMock, dashboard, "alpha-orch")
        fetchMock.mockImplementation(() => Promise.resolve(jsonResponse(200, {...liveList, sessions: []})))
        await wrapper.get(".children a").trigger("click")
        await flushPromises()
        expect(fetchMock.mock.calls.map(call => call[0])).toEqual([
            "/api/containers/alpha-orch/sessions",
            "/api/containers/alpha-orch/sessions/history?limit=20&offset=0",
            "/api/containers/alpha-task-a/sessions",
            "/api/containers/alpha-task-a/sessions/history?limit=20&offset=0",
        ])
        expect(wrapper.text()).not.toContain("Fix the login bug")
        expect(wrapper.text()).toContain("No sessions")
    })

    it("lists live sessions first, marked live, then the recorded ones", async () => {
        const fetchMock = serve()
        const {wrapper} = await mountContainer(fetchMock)

        expect(fetchMock.mock.calls[0][0]).toBe("/api/containers/alpha-1/sessions")
        const rows = wrapper.findAll("li.session")
        expect(rows).toHaveLength(2)
        expect(rows[0].text()).toContain("Fix the login bug")
        expect(rows[0].text().includes("live")).toBe(true)
        expect(rows[1].text()).toContain("Claude session")
        expect(rows[1].text().includes("live")).toBe(false)
    })

    it("opens a row's transcript through the session route", async () => {
        const {wrapper} = await mountContainer(serve())
        expect(wrapper.findAll("li.session a")[0].attributes("href")).toBe(
            "/repos/alpha/sessions/claude/s-live",
        )
    })

    it("says so when the container has no sessions", async () => {
        const empty = {...liveList, sessions: []}
        const {wrapper} = await mountContainer(serve(empty, empty))
        expect(wrapper.text()).toContain("No sessions")
    })

    it("says the container was not found on a 404", async () => {
        const {wrapper} = await mountContainer(serve({detail: "x"}, {detail: "x"}, 404))
        expect(wrapper.text()).toContain("Container not found")
        expect(wrapper.get(".notice").classes()).toContain("ui-notice")
    })

    it("shows the live sessions while the history is still loading", async () => {
        let answerHistory: (r: Response) => void = () => {}
        const fetchMock = vi.fn<typeof fetch>((url) => String(url).includes("/sessions/history?")
            ? new Promise<Response>(resolve => { answerHistory = resolve })
            : Promise.resolve(jsonResponse(200, liveList)))
        const {wrapper} = await mountContainer(fetchMock)

        expect(wrapper.findAll("li.session")).toHaveLength(1)
        expect(wrapper.text()).toContain("Fix the login bug")
        expect(wrapper.text()).toContain("Loading earlier sessions…")
        expect(wrapper.text()).not.toContain("No sessions")

        const scroll = vi.spyOn(window, "scrollTo").mockImplementation(() => {})
        scroll.mockClear()
        answerHistory(jsonResponse(200, historyList))
        await flushPromises()
        expect(scroll).not.toHaveBeenCalled()
        scroll.mockRestore()
        expect(wrapper.findAll("li.session")).toHaveLength(2)
        expect(wrapper.text()).not.toContain("Loading earlier sessions…")
    })

    it("keeps the live sessions when the history fails", async () => {
        const fetchMock = vi.fn<typeof fetch>((url) => Promise.resolve(String(url).includes("/sessions/history?")
            ? jsonResponse(500, {detail: "x"})
            : jsonResponse(200, liveList)))
        const {wrapper} = await mountContainer(fetchMock)

        expect(wrapper.findAll("li.session")).toHaveLength(1)
        expect(wrapper.text()).toContain("Earlier sessions could not be loaded.")
    })

    it("shows a session in both answers once, as live", async () => {
        const both = {...historyList, sessions: [{...liveList.sessions[0], live: false}, ...historyList.sessions]}
        const {wrapper} = await mountContainer(serve(liveList, both))

        const rows = wrapper.findAll("li.session")
        expect(rows).toHaveLength(2)
        expect(rows[0].text().includes("live")).toBe(true)
        expect(rows[1].text()).toContain("Claude session")
    })
})

async function openContainerMenu(wrapper: ReturnType<typeof mount>) {
    await wrapper.get('header h1 button.crumb-trigger').trigger('click')
    await flushPromises()
    await flushPromises()
}
async function openCardAction(wrapper: ReturnType<typeof mount>, labels: string[]) {
    const card = wrapper.get<HTMLElement>('[role="dialog"] [data-container="alpha-1"]').element
    const user = userEvent.setup()
    await user.click(getByRole(card, 'button', {name: '1'}))
    for (const label of labels) await user.click(getByRole(wrapper.element, 'button', {name: label}))
    await flushPromises()
}

it('opens scoped egress rules from the breadcrumb card menu and sends remove/add without forms', async () => {
    updateSettings({liveSessionsOnly: false})
    let handlers!: SocketHandlers
    const sent: import('../protocol').ClientMessage[] = []
    const dashboard = new Dashboard(h => { handlers = h; return {start() {}, stop() {}, send(m) { sent.push(m) }} })
    dashboard.start()
    handlers.onConnectionChange?.(true)
    handlers.onMessage({type: 'hello', v: PROTOCOL_VERSION, device_name: 'test', view_timeout_seconds: 70})
    handlers.onMessage({type: 'action_menus', v: PROTOCOL_VERSION, disabled: false, sections: MENU_SECTIONS, containers: {
        'alpha-1': [{label: 'Network', icon: 'network', items: [{id: 'egress', label: 'Egress…', section: '', danger: false, view: 'egress'}]}],
    }})
    const view = structuredClone(samples.front_pages.agent_sessions) as FrontPageView
    view.repos[0]!.containers[0]!.name = 'alpha-1'
    view.repos[0]!.containers[0]!.short_name = '1'
    dashboard.state.view = view
    dashboard.state.actionMenus = {'alpha-1': [{label: 'Network', icon: 'network', items: [{id: 'egress', label: 'Egress…', section: '', danger: false, view: 'egress'}]}]}
    const {wrapper} = await mountContainer(serve(), dashboard)
    await openContainerMenu(wrapper)
    const popup = wrapper.get<HTMLElement>('[role="dialog"]').element
    expect(popup.querySelector('[data-container="alpha-1"]')).not.toBeNull()
    expect(popup.textContent).not.toContain('Network')
    await openCardAction(wrapper, ['Network', 'Egress…'])
    const request = sent.filter(m => m.type === 'get_action_view').find(m => m.view === 'egress')!
    expect(request).toMatchObject({view: 'egress', name: 'alpha-1'})
    const remove = {id: 'remove-extra', label: 'Remove', section: 'Network', danger: false}
    const add = {id: 'add-rule', label: 'Add rule', section: 'Network', danger: false}
    handlers.onMessage({type: 'action_view', v: PROTOCOL_VERSION, request_id: request.request_id, error: null, add, rows: [
        {entry: 'repo.example', source: 'repo', redundant: false, remove: null},
        {entry: 'extra.example', source: 'container', redundant: false, remove},
    ]})
    await flushPromises()
    const panel = wrapper.get('[aria-label="Scoped egress rules"]')
    expect(panel.text()).toContain('repo.example')
    expect(panel.text()).toContain('Repository · read-only')
    expect(panel.find('form').exists()).toBe(false)
    handlers.onConnectionChange?.(false)
    await flushPromises()
    expect(panel.text()).toContain('disconnected')
    expect(panel.text()).not.toContain('extra.example')
    handlers.onConnectionChange?.(true)
    handlers.onMessage({type: 'front_page', v: PROTOCOL_VERSION, view: {...view, seq: view.seq + 1}})
    await flushPromises()
    const retry = sent.filter(m => m.type === 'get_action_view').at(-1)!
    handlers.onMessage({type: 'action_view', v: PROTOCOL_VERSION, request_id: retry.request_id, error: null, add: null, rows: [
        {entry: 'extra.example', source: 'container', redundant: false, remove},
    ]})
    await flushPromises()
    expect(panel.findAll('button').some(button => button.text() === 'Add rule')).toBe(false)
    await panel.get('[aria-label="Remove extra.example"]').trigger('click')
    expect(sent.at(-1)).toMatchObject({type: 'run_menu_item', item_id: 'remove-extra'})
    await flushPromises()
    expect(wrapper.find('[aria-label="Egress for alpha-1"]').exists()).toBe(false)
    await openContainerMenu(wrapper)
    await openCardAction(wrapper, ['Network', 'Egress…'])
    const next = sent.filter(m => m.type === 'get_action_view').at(-1)!
    handlers.onMessage({type: 'action_view', v: PROTOCOL_VERSION, request_id: next.request_id, error: null, rows: [], add})
    await flushPromises()
    await wrapper.get('[aria-label="Scoped egress rules"]').findAll('button').find(button => button.text() === 'Add rule')!.trigger('click')
    expect(sent.at(-1)).toMatchObject({type: 'run_menu_item', item_id: 'add-rule'})
    wrapper.unmount()
})

it("opens a requested section when the shared details are already cached", async () => {
    let handlers!: SocketHandlers
    const sent: import('../protocol').ClientMessage[] = []
    const dashboard = new Dashboard(h => { handlers = h; return {start() {}, stop() {}, send(m) { sent.push(m) }} })
    dashboard.start(); handlers.onConnectionChange?.(true); dashboard.state.view = orchestrationView()
    const release = dashboard.containerDetails('alpha-orch', () => {})
    const request = sent.find(m => m.type === 'container_details')!
    handlers.onMessage({type: 'container_details', v: PROTOCOL_VERSION, request_id: request.request_id,
        details: {name: 'alpha-orch', card: {sessions: [], cpu: {percent: 12, limit_cores: null, load_level: 'ok'}, memory: {used_bytes: 1024, limit_bytes: null, load_level: 'ok'}, git: {ahead: 1, behind: 0}}, history: [], uptime_seconds: 90, base_image: 'Cached image', mode: 'clone'}})
    release()
    const scroll = vi.fn()
    const original = Element.prototype.scrollIntoView
    Element.prototype.scrollIntoView = scroll
    try {
        const {wrapper} = await mountContainer(serve(), dashboard, 'alpha-orch?section=metadata')
        expect(wrapper.text()).toContain('Cached image')
        expect(sent.filter(m => m.type === 'container_details')).toHaveLength(1)
        expect(scroll).toHaveBeenCalledTimes(1)
        expect(scroll.mock.instances[0]).toBe(wrapper.get('[data-section="metadata"]').element)
        wrapper.unmount()
    } finally { Element.prototype.scrollIntoView = original; dashboard.stop() }
})

it('keeps Details closed when a deep link targets attention', async () => {
    const dashboard = new Dashboard(() => ({start() {}, stop() {}, send() {}}))
    dashboard.state.view = orchestrationView()
    vi.spyOn(dashboard, 'containerDetails').mockImplementation((name, receive) => {
        receive({name, card: {sessions: [], cpu: {percent: null, limit_cores: null, load_level: 'ok'}, memory: {used_bytes: null, limit_bytes: null, load_level: 'ok'}, git: {ahead: null, behind: null}, network: 'loose', exceptions: {loose: true, loose_seconds_left: null, mounts: [], egress: []}}, history: [], uptime_seconds: 90, base_image: null, mode: 'clone'})
        return () => {}
    })
    const original = Element.prototype.scrollIntoView
    Element.prototype.scrollIntoView = vi.fn()
    const {wrapper} = await mountContainer(serve(), dashboard, 'alpha-orch?section=attention')
    try {
        expect(wrapper.get('[aria-label="Needs attention"]').text()).toContain('Network')
        expect(wrapper.findAll('button').find(button => button.text().startsWith('Details'))!.attributes('aria-expanded')).toBe('false')
        expect(wrapper.find('[data-section="exceptions"]').exists()).toBe(false)
    } finally { wrapper.unmount(); Element.prototype.scrollIntoView = original }
})

it('collapses Details when navigating directly to a child with loaded details', async () => {
    const dashboard = new Dashboard(() => ({start() {}, stop() {}, send() {}}))
    dashboard.state.view = orchestrationView()
    vi.spyOn(dashboard, 'containerDetails').mockImplementation((name, receive) => {
        receive({name, card: {sessions: [], cpu: {percent: null, limit_cores: null, load_level: 'ok'}, memory: {used_bytes: null, limit_bytes: null, load_level: 'ok'}, git: {ahead: null, behind: null}}, history: [], uptime_seconds: 90, base_image: null, mode: 'clone'})
        return () => {}
    })
    const {wrapper, router} = await mountContainer(serve(), dashboard, 'alpha-orch')
    try {
        const toggle = () => wrapper.findAll('button').find(button => button.text().startsWith('Details'))!
        await toggle().trigger('click')
        expect(toggle().attributes('aria-expanded')).toBe('true')
        await router.push('/containers/alpha-task-a')
        await flushPromises()
        expect(toggle().attributes('aria-expanded')).toBe('false')
    } finally { wrapper.unmount() }
})

it('counts only exceptions listed in Details and pluralizes one', async () => {
    const dashboard = new Dashboard(() => ({start() {}, stop() {}, send() {}}))
    const value = {name: 'alpha-orch', card: {sessions: [], cpu: {percent: null, limit_cores: null, load_level: 'ok' as const}, memory: {used_bytes: null, limit_bytes: null, load_level: 'ok' as const}, git: {ahead: null, behind: null}, exceptions: {loose: true, loose_seconds_left: 120, mounts: [], egress: [] as string[]}}, history: [], uptime_seconds: 90, base_image: null, mode: 'clone' as const}
    vi.spyOn(dashboard, 'containerDetails').mockImplementation((_name, receive) => { receive(value); return () => {} })
    const {wrapper} = await mountContainer(serve(), dashboard, 'alpha-orch')
    try {
        const summary = wrapper.get('.disclosure-detail')
        expect(summary.text()).toContain('0 exceptions')
    } finally { wrapper.unmount() }
    value.card.exceptions.egress.push('pypi.org')
    const single = await mountContainer(serve(), dashboard, 'alpha-orch')
    try { expect(single.wrapper.get('.disclosure-detail').text()).toContain('1 exception ·') }
    finally { single.wrapper.unmount() }
})

it('scrolls when a requested section appears after its details', async () => {
    const dashboard = new Dashboard(() => ({start() {}, stop() {}, send() {}}))
    dashboard.state.view = orchestrationView()
    let receive!: Parameters<typeof dashboard.containerDetails>[1]
    vi.spyOn(dashboard, 'containerDetails').mockImplementation((_name, callback) => { receive = callback; return () => {} })
    const {wrapper} = await mountContainer(serve(), dashboard, 'alpha-orch?section=mounts')
    const original = Element.prototype.scrollIntoView
    const scroll = vi.fn()
    Element.prototype.scrollIntoView = scroll
    try {
        const details = {name: 'alpha-orch', card: {sessions: [], cpu: {percent: null, limit_cores: null, load_level: 'ok' as const}, memory: {used_bytes: null, limit_bytes: null, load_level: 'ok' as const}, git: {ahead: null, behind: null}}, history: [], uptime_seconds: 90, base_image: null, mode: 'clone' as const}
        receive(details)
        await flushPromises()
        expect(wrapper.find('[data-section="mounts"]').exists()).toBe(false)
        expect(scroll).not.toHaveBeenCalled()
        receive({...details, card: {...details.card, exceptions: {loose: false, loose_seconds_left: null, mounts: [], egress: []}}})
        await flushPromises()
        expect(scroll).toHaveBeenCalledTimes(1)
        expect(scroll.mock.instances[0]).toBe(wrapper.get('[data-section="mounts"]').element)
    } finally { Element.prototype.scrollIntoView = original; wrapper.unmount(); dashboard.stop() }
})

it("scrolls to a requested details section once after loading and again after navigation", async () => {
    let handlers!: SocketHandlers
    const sent: import('../protocol').ClientMessage[] = []
    const dashboard = new Dashboard(h => { handlers = h; return {start() {}, stop() {}, send(m) { sent.push(m) }} })
    dashboard.start(); handlers.onConnectionChange?.(true); dashboard.state.view = orchestrationView()
    const {wrapper, router} = await mountContainer(serve(), dashboard, 'alpha-orch')
    const scroll = vi.fn()
    const original = Element.prototype.scrollIntoView
    Element.prototype.scrollIntoView = scroll
    try {
        await router.push('/containers/alpha-orch?section=mounts')
        const request = sent.find(m => m.type === 'container_details')!
        const details = {name: 'alpha-orch', card: {sessions: [], cpu: {percent: 12, limit_cores: null, load_level: 'ok' as const}, memory: {used_bytes: 1024, limit_bytes: null, load_level: 'ok' as const}, git: {ahead: 1, behind: 0}, fresh_tokens: 12345, exceptions: {loose: true, loose_seconds_left: 120, mounts: [], egress: ['pypi.org']}}, history: [], uptime_seconds: 90, base_image: 'Shared image', mode: 'clone' as const}
        expect(scroll).not.toHaveBeenCalled()
        handlers.onMessage({type: 'container_details', v: PROTOCOL_VERSION, request_id: request.request_id, details})
        await flushPromises()
        expect(wrapper.findAll('button').find(button => button.text().startsWith('Details'))!.text()).toContain('1 exception · Uptime 1m · Tokens 12k')
        expect(scroll).toHaveBeenCalledTimes(1)
        expect(scroll.mock.instances[0]).toBe(wrapper.get('[data-section="mounts"]').element)
        // Refreshes must not pull the reader back to the requested section.
        dashboard.state.cardSettings = {...dashboard.state.cardSettings!, fields: [], popup: ['metadata']}
        await flushPromises()
        expect(wrapper.findAll('button').find(button => button.text().startsWith('Details'))!.text()).toContain('1 exception · Uptime 1m · Tokens 12k')
        expect(scroll).toHaveBeenCalledTimes(1)
        await router.push('/containers/alpha-orch?section=exceptions')
        await flushPromises()
        expect(scroll).toHaveBeenCalledTimes(2)
        expect(scroll.mock.instances[1]).toBe(wrapper.get('[data-section="exceptions"]').element)
        await router.push('/containers/alpha-orch')
        await router.push('/containers/alpha-orch?section=exceptions')
        await flushPromises()
        expect(scroll).toHaveBeenCalledTimes(3)
        // Re-activating the same link is an explicit jump, not a live refresh.
        await router.push('/containers/alpha-orch?section=exceptions')
        await flushPromises()
        expect(scroll).toHaveBeenCalledTimes(4)
    } finally {
        Element.prototype.scrollIntoView = original
        wrapper.unmount(); dashboard.stop()
    }
})

it('reveals resource history for a delayed activity link without changing popup preferences', async () => {
    let handlers!: SocketHandlers
    const sent: import('../protocol').ClientMessage[] = []
    const dashboard = new Dashboard(h => { handlers = h; return {start() {}, stop() {}, send(m) { sent.push(m) }} })
    dashboard.start(); handlers.onConnectionChange?.(true); dashboard.state.view = orchestrationView()
    dashboard.state.cardSettings = {...dashboard.state.cardSettings!, fields: [], popup: ['metadata']}
    const original = Element.prototype.scrollIntoView
    const scroll = vi.fn()
    Element.prototype.scrollIntoView = scroll
    const {wrapper, router} = await mountContainer(serve(), dashboard, 'alpha-orch?section=activity')
    try {
        expect(scroll).not.toHaveBeenCalled()
        const request = sent.find(m => m.type === 'container_details')!
        handlers.onMessage({type: 'container_details', v: PROTOCOL_VERSION, request_id: request.request_id,
            details: {name: 'alpha-orch', card: {sessions: [], cpu: {percent: 12, limit_cores: null, load_level: 'ok'}, memory: {used_bytes: 1024, limit_bytes: null, load_level: 'ok'}, git: {ahead: 1, behind: 0}}, history: [], uptime_seconds: 90, base_image: 'Ubuntu', mode: 'clone'}})
        await flushPromises()
        expect(wrapper.get('[data-section="activity"]').text()).toContain('CPU')
        expect(wrapper.get('[data-section="activity"]').text()).toContain('MEM')
        expect(scroll).toHaveBeenCalled()
        expect(dashboard.state.cardSettings?.popup).toEqual(['metadata'])
        await router.push('/containers/alpha-orch')
        await flushPromises()
        expect(wrapper.find('[data-section="activity"]').exists()).toBe(false)
    } finally {
        Element.prototype.scrollIntoView = original; wrapper.unmount(); dashboard.stop()
    }
})

it("shows the live card from the front page over the fetched details", async () => {
    let handlers!: SocketHandlers
    const sent: import('../protocol').ClientMessage[] = []
    const dashboard = new Dashboard(h => { handlers = h; return {start() {}, stop() {}, send(m) { sent.push(m) }} })
    dashboard.start(); handlers.onConnectionChange?.(true)
    const view = orchestrationView()
    const row = view.repos.flatMap(repo => repo.containers).find(item => item.name === 'alpha-orch')!
    const card = (task: string) => ({sessions: [{agent: 'claude', state: 'busy', activity_age_seconds: 1, latest_task: task}], cpu: {percent: 12, limit_cores: null, load_level: 'ok' as const}, memory: {used_bytes: 1024, limit_bytes: null, load_level: 'ok' as const}, git: {ahead: 1, behind: 0}})
    row.card = card('Live task one')
    dashboard.state.view = view
    const {wrapper} = await mountContainer(serve(), dashboard, 'alpha-orch')
    const request = sent.find(m => m.type === 'container_details')!
    handlers.onMessage({type: 'container_details', v: PROTOCOL_VERSION, request_id: request.request_id,
        details: {name: 'alpha-orch', card: card('Fetched task'), history: [], uptime_seconds: 90, base_image: 'Ubuntu', mode: 'clone'}})
    await flushPromises()
    await wrapper.findAll('button').find(button => button.text().startsWith('Details'))!.trigger('click')
    const body = () => wrapper.get('.page').text()
    expect(body()).toContain('Live task one')
    const next = orchestrationView()
    next.repos.flatMap(repo => repo.containers).find(item => item.name === 'alpha-orch')!.card = card('Live task two')
    handlers.onMessage({type: 'front_page', v: PROTOCOL_VERSION, view: next})
    await flushPromises()
    expect(body()).toContain('Live task two')
    expect(body()).toContain('Ubuntu')
    expect(sent.filter(m => m.type === 'container_details')).toHaveLength(1)
    wrapper.unmount(); dashboard.stop()
})
