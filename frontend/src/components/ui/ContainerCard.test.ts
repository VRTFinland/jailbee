import {flushPromises, mount} from "@vue/test-utils"
import {describe, expect, it, vi, afterEach} from "vitest"
import {Dashboard, DASHBOARD} from "../../dashboard"
import type {SocketHandlers} from "../../socket"
import {createMemoryHistory, createRouter} from "vue-router"
import {createAppRouter} from "../../router"
import {PROTOCOL_VERSION, type ClientMessage, type ContainerRow} from "../../protocol"
import ContainerCard from "./ContainerCard.vue"
import StatusChip from "./StatusChip.vue"
import {getByRole} from "@testing-library/dom"
import {MENU_SECTIONS} from "../../test-fixtures"
import samples from "../../test-data/protocol-samples.json"
import {CONTEXT_SAMPLES} from './context-samples'

const row: ContainerRow = {
    name: "alpha", short_name: "alpha", agent: "waiting", state: "Running", phase: null,
    cells: ["alpha"], depth: 0, orchestrator: false, child_count: 0, child: null,
    card: {sessions: [{agent: "one", state: "waiting", activity_age_seconds: 300},
        {agent: "two", state: "busy", activity_age_seconds: 10}],
    cpu: {percent: null, limit_cores: null, load_level: "ok"},
    memory: {used_bytes: null, limit_bytes: null, load_level: "ok"}, git: {ahead: null, behind: null}},
}
/** The routes the card and its panel navigate between, without login guards. */
function stubRouter() {
    const stub = {template: "<div />"}
    return createRouter({history: createMemoryHistory(), routes: [
        {path: "/", name: "front", component: stub},
        {path: "/containers/:name", name: "container", component: stub},
        {path: "/repos/:prefix/sessions/:agent/:sessionId", name: "session", component: stub},
    ]})
}
function render(value: ContainerRow) {
    return mount(ContainerCard, {props: {row: value}, global: {plugins: [createAppRouter(createMemoryHistory())]}})
}

afterEach(() => { vi.useRealTimers(); vi.unstubAllGlobals(); document.body.innerHTML = "" })

it.each(['cpu', 'memory'])('opens %s resource history from the card', async metric => {
    const router = stubRouter()
    await router.push('/')
    const card = mount(ContainerCard, {props: {row, compact: true}, global: {plugins: [router]}})
    await card.get(`[data-resource-action="${metric}"]`).trigger('click')
    await flushPromises()
    expect(router.currentRoute.value.fullPath).toBe('/containers/alpha?section=activity')
    expect(card.emitted('navigate')).toHaveLength(1)
    expect(card.emitted('open')).toBeUndefined()
})

it.each(['context', 'tokens'])('opens the attributed session from %s', async metric => {
    const router = stubRouter()
    await router.push('/')
    const session = {agent: 'claude', state: 'busy', activity_age_seconds: 1, session_id: 'chosen', context: CONTEXT_SAMPLES.normal}
    const value = {...row, card: {...row.card!, sessions: [session], context: CONTEXT_SAMPLES.normal, fresh_tokens: 500}}
    const card = mount(ContainerCard, {props: {row: value, prefix: 'repo', compact: true}, global: {plugins: [router]}})
    await card.get(`[data-session-action="${metric}"]`).trigger('click')
    await flushPromises()
    expect(router.currentRoute.value.fullPath).toBe('/repos/repo/sessions/claude/chosen')
    expect(card.emitted('navigate')).toHaveLength(1)
    expect(card.emitted('open')).toBeUndefined()
})

it.each(['context', 'tokens'])('explains the %s session action when it is inspected', async metric => {
    vi.useFakeTimers()
    const session = {agent: 'claude', state: 'busy', activity_age_seconds: 1, session_id: 'chosen', context: CONTEXT_SAMPLES.normal}
    const value = {...row, card: {...row.card!, sessions: [session], context: CONTEXT_SAMPLES.normal, fresh_tokens: 500}}
    const card = mount(ContainerCard, {attachTo: document.body, props: {row: value, prefix: 'repo'}, global: {plugins: [stubRouter()]}})
    await vi.advanceTimersByTimeAsync(1)
    const action = card.get(`[data-session-action="${metric}"]`)
    expect(action.element.tagName).toBe('A')
    expect(action.attributes('aria-description')).toContain('Open session')
    await action.trigger('pointerenter', {pointerType: 'mouse'})
    await vi.advanceTimersByTimeAsync(349)
    expect(document.querySelector('[role="tooltip"]')).toBeNull()
    await vi.advanceTimersByTimeAsync(1)
    expect(document.getElementById(action.attributes('aria-describedby')!)?.textContent).toContain('Open session')
    await action.trigger('pointerleave', {pointerType: 'mouse'})
    expect(action.attributes('aria-describedby')).toBeUndefined()
    card.unmount()
})

it.each([['repo', true], [undefined, false]])('names the reason for a context reading (prefix %s)', (prefix, linked) => {
    const session = {agent: 'claude', state: 'busy', activity_age_seconds: 1, session_id: 'chosen', context: CONTEXT_SAMPLES.optimize}
    const value = {...row, card: {...row.card!, sessions: [session], context: CONTEXT_SAMPLES.optimize}}
    const card = mount(ContainerCard, {props: {row: value, prefix}, global: {plugins: [stubRouter()]}})
    const reading = card.get('[aria-label="Context 300k, 30 percent, Optimize: reached 300k tokens; a smaller context would be faster and cheaper"]')
    expect(reading.attributes('aria-description')).toBe(`300000 / 1000000 tokens${linked ? '\nOpen session' : ''}`)
    expect(reading.element.tagName).toBe(linked ? 'A' : 'SPAN')
    card.unmount()
})

it('gives the exact context without inventing a missing window', () => {
    const context = {...CONTEXT_SAMPLES.normal, context_tokens: 910001, context_window: null, context_percent: null}
    const card = mount(ContainerCard, {props: {row: {...row, card: {...row.card!, context}}}, global: {plugins: [stubRouter()]}})
    expect(card.get('[aria-label^="Context 910k"]').attributes('aria-description')).toBe('910001 tokens')
    card.unmount()
})

it('does not offer disabled mount and egress actions', async () => {
    const dashboard = new Dashboard(() => ({start() {}, stop() {}, send() {}}))
    dashboard.state.actionMenus = {alpha: [
        {id: 'mounts', label: 'Mounts', view: 'mounts', section: '', danger: false, disabled: true},
        {id: 'egress', label: 'Egress', view: 'egress', section: '', danger: false, disabled: true},
    ]}
    const exceptions = {loose: true, loose_seconds_left: null, egress: ['example.org'], mounts: [{kind: 'docs', letter: 'D', attached: true, configured: true, level: 'hour' as const, seconds_left: 100}]}
    const card = mount(ContainerCard, {attachTo: document.body, props: {row: {...row, card: {...row.card!, exceptions}}}, global: {plugins: [stubRouter()], provide: {[DASHBOARD]: dashboard}}})
    await card.get('[data-exceptions]').trigger('click')
    await flushPromises()
    expect(document.body.querySelectorAll('[data-exception]')).toHaveLength(3)
    expect(document.body.querySelector('[data-exception] button, button[data-exception]')).toBeNull()
    card.unmount()
})

it('hands mounts to the shared owner before its exception disappears in a live update', async () => {
    const dashboard = new Dashboard(() => ({start() {}, stop() {}, send() {}}))
    vi.spyOn(dashboard, 'actionView').mockReturnValue(() => {})
    dashboard.state.actionMenus = {alpha: [{id: 'mounts', label: 'Mounts', view: 'mounts', section: '', danger: false}]}
    const exceptions = {loose: false, loose_seconds_left: null, egress: [], mounts: [{kind: 'docs', letter: 'D', attached: true, configured: true, level: 'hour' as const, seconds_left: 100}]}
    const openMounts = vi.fn()
    const card = mount(ContainerCard, {attachTo: document.body, props: {row: {...row, card: {...row.card!, exceptions}}}, global: {plugins: [stubRouter()], provide: {[DASHBOARD]: dashboard, 'open-mounts': openMounts}}})
    await card.get('[data-exceptions]').trigger('click')
    await flushPromises()
    document.body.querySelector<HTMLButtonElement>('button[data-exception="mounts"]')!.click()
    expect(openMounts).toHaveBeenCalledExactlyOnceWith('alpha')
    await card.setProps({row: {...row, card: {...row.card!, exceptions: {...exceptions, mounts: []}}}})
    expect(card.find('[data-exceptions]').exists()).toBe(false)
    expect(openMounts).toHaveBeenCalledTimes(1)
    card.unmount()
})

it('does not offer a session action for ambiguous metrics', () => {
    const session = {agent: 'claude', state: 'busy', activity_age_seconds: 1, session_id: 'one', context: CONTEXT_SAMPLES.normal}
    const value = {...row, card: {...row.card!, sessions: [session, {...session, session_id: 'two'}], context: CONTEXT_SAMPLES.normal, fresh_tokens: 500}}
    const card = mount(ContainerCard, {props: {row: value, prefix: 'repo'}, global: {plugins: [stubRouter()]}})
    expect(card.find('[data-session-action]').exists()).toBe(false)
})

it("marks selected cards and shows empty circles only while selecting", async () => {
    const card = mount(ContainerCard, {props: {row, selectionEnabled: true}, global: {plugins: [stubRouter()]}})
    expect(card.find('[data-selection-mark]').exists()).toBe(false)
    await card.setProps({selecting: true})
    expect(card.get('[data-selection-mark]').attributes('data-selection-mark')).toBe('empty')
    await card.setProps({selected: true})
    expect(card.get('[data-selection-mark]').attributes('data-selection-mark')).toBe('checked')
    expect(card.get('[data-selection-mark]').text()).toContain('✓')
    expect(card.classes()).toContain('selected')
    await card.get('a.list-row-link').trigger('click')
    expect(card.emitted('select')).toHaveLength(1)
    card.unmount()
})

it("shows active and total children with orchestration state breakdown", () => {
    const card = render({...row, orchestrator: true, child_count: 4, active_child_count: 2, child_states: {working: 2, done: 1, imported: 1}})
    expect(card.get('[data-child-count]').text()).toContain('2/4')
    expect(card.get('[aria-label="2 of 4 children active"]').attributes('aria-description')).toBe('2 working\n1 done\n1 imported')
    expect(render({...row, orchestrator: true, child_count: 0}).find('[data-child-count]').exists()).toBe(false)
})

it("shows the live creation phase with a busy indicator", () => {
    const card = render({...row, state: '—', phase: 'job', create_phase: 'cloning'})
    expect(card.get('[role="status"]').text()).toContain('Creating · cloning')
    expect(card.find('[aria-label="Creating · cloning"] .spinner').exists()).toBe(true)
})

it('deduplicates creation progress without hiding concurrent work', () => {
    const dashboard = new Dashboard(() => ({start() {}, stop() {}, send() {}}))
    dashboard.state.actionEntries = [
        {entry_id: 1, request_id: 'create', argv: ['new', '--background', '--', 'alpha', 'main'], target: 'alpha', origin: 'web', state: 'running', finished: false},
        {entry_id: 2, argv: ['restart', 'alpha'], target: 'alpha', origin: 'web', state: 'running', finished: false},
    ]
    dashboard.state.pendingActions = [
        {requestId: 'create', label: 'New container…', target: 'alpha'},
        {requestId: 'update', label: 'Updating PR…', target: 'alpha'},
    ]
    const card = mount(ContainerCard, {props: {row: {...row, state: '—', phase: 'job', create_phase: 'cloning'}}, global: {plugins: [stubRouter()], provide: {[DASHBOARD]: dashboard}}})
    expect(card.findAll('[role="status"]').map(status => status.text())).toEqual(['Creating · cloning · Updating PR… · restart alpha'])
    card.unmount()
})

it.each([false, true])("shows one busy indicator for a pending action (compact: %s)", async compact => {
    const dashboard = new Dashboard(() => ({start() {}, stop() {}, send() {}}))
    dashboard.state.pendingActions = [{requestId: "1", label: "Restarting…", target: "alpha"}]
    const card = mount(ContainerCard, {props: {row, compact}, global: {plugins: [stubRouter()], provide: {[DASHBOARD]: dashboard}}})
    dashboard.state.actionMenus = {alpha: [{id: 'restart', label: 'Restart', section: '', danger: false}]}
    await flushPromises()
    expect(card.get('[role="status"]').text()).toBe("Restarting…")
    expect(card.get('[data-row-menu]').find('.menu-button-ring').exists()).toBe(false)
    dashboard.state.pendingActions = []
    await flushPromises()
    expect(card.find('[role="status"]').exists()).toBe(false)
})

it("keeps distinct running actions visible across pending and shared transitions", async () => {
    const dashboard = new Dashboard(() => ({start() {}, stop() {}, send() {}}))
    dashboard.state.pendingActions = [{requestId: 'r1', entryId: 1, label: 'Updating PR…', target: 'alpha'}]
    dashboard.state.actionEntries = [
        {entry_id: 1, request_id: 'r1', argv: ['pr', 'update'], target: 'alpha', origin: 'web', state: 'running', finished: false},
        {entry_id: 2, argv: ['restart', 'alpha'], target: 'alpha', origin: 'web', state: 'running', finished: false},
    ]
    const card = mount(ContainerCard, {props: {row}, global: {plugins: [stubRouter()], provide: {[DASHBOARD]: dashboard}}})
    expect(card.findAll('[role="status"]').map(status => status.text())).toEqual(['Updating PR… · restart alpha'])
    dashboard.state.pendingActions = []
    await flushPromises()
    expect(card.findAll('[role="status"]').map(status => status.text())).toEqual(['pr update · restart alpha'])
    dashboard.state.actionEntries[0]!.finished = true
    await flushPromises()
    expect(card.findAll('[role="status"]').map(status => status.text())).toEqual(['restart alpha'])
})

it("shows the merge on the card and its action button", async () => {
    const dashboard = new Dashboard(() => ({start() {}, stop() {}, send() {}}))
    dashboard.state.actionMenus = {alpha: [{id: 'merge', label: 'Merge', section: '', danger: false}]}
    dashboard.state.actionEntries = [{entry_id: 9, argv: ['merge', 'alpha', '--into', 'dev'], target: 'alpha', origin: 'web', state: 'running', finished: false}]
    const card = mount(ContainerCard, {props: {row}, global: {plugins: [stubRouter()], provide: {[DASHBOARD]: dashboard}}})
    expect(card.get('[role="status"]').text()).toBe('Merging into dev…')
    expect(card.get('[data-row-menu]').find('.menu-button-ring').exists()).toBe(false)
    dashboard.state.actionEntries = []
    await flushPromises()
    expect(card.find('[role="status"]').exists()).toBe(false)
})

describe("Container card files", () => {
    const sections = MENU_SECTIONS
    function menuItems(state: "Running" | "Stopped") {
        return [
            {id: "files", label: "Files", section: "", danger: false, icon: "files", view: "files" as const, ...(state === "Running" ? {} : {disabled: true})},
            {id: "sessions", label: "Sessions", section: "", danger: false, icon: "sessions", view: "sessions" as const},
            {id: "destroy", label: "Destroy", section: "", danger: true, icon: "destroy"},
        ]
    }
    async function mountCard(state: "Running" | "Stopped", actionsDisabled = false) {
        const sent: ClientMessage[] = []
        const dashboard = new Dashboard(() => ({start() {}, stop() {}, send(message: ClientMessage) { sent.push(message) }}))
        dashboard.state.fileRoots = [{name: "alpha", path: "/home/dev/alpha", state}]
        dashboard.state.actionsDisabled = actionsDisabled
        dashboard.state.actionMenus = {alpha: menuItems(state)}
        dashboard.state.menuSections = sections
        const stub = {template: "<div />"}
        const router = createRouter({history: createMemoryHistory(), routes: [
            {path: "/", name: "front", component: stub},
            {path: "/containers/:name", name: "container", component: stub},
            {path: "/containers/:name/files/:path(.*)*", name: "container-files", component: stub},
        ]})
        await router.push("/")
        const card = mount(ContainerCard, {props: {row: {...row, state}}, attachTo: document.body, global: {plugins: [router], provide: {[DASHBOARD]: dashboard}}})
        return {card, router, sent}
    }

    it("has no Files button of its own", async () => {
        const {card} = await mountCard("Running")
        expect(card.findAll("button").filter(button => button.text() === "Files")).toEqual([])
        card.unmount()
    })

    it("opens the container's files from the Files menu item while running", async () => {
        const {card, router, sent} = await mountCard("Running")
        await card.get('[aria-label="Actions for alpha"]').trigger("click")
        await flushPromises()
        ;(getByRole(document.body, "menuitem", {name: "Files"}) as HTMLElement).click()
        await flushPromises()
        expect(router.currentRoute.value.name).toBe("container-files")
        expect(router.currentRoute.value.params).toEqual({name: "alpha", path: ["home", "dev", "alpha"]})
        expect(sent.filter(message => message.type === "run_menu_item")).toEqual([])
        card.unmount()
    })

    it("disables the Files menu item for a stopped container", async () => {
        const {card} = await mountCard("Stopped")
        await card.get('[aria-label="Actions for alpha"]').trigger("click")
        await flushPromises()
        expect(getByRole(document.body, "menuitem", {name: "Files"}).getAttribute("aria-disabled")).toBe("true")
        card.unmount()
    })

    it("opens the container's sessions from the Sessions menu item", async () => {
        const {card, router} = await mountCard("Running")
        await card.get('[aria-label="Actions for alpha"]').trigger("click")
        await flushPromises()
        ;(getByRole(document.body, "menuitem", {name: "Sessions"}) as HTMLElement).click()
        await flushPromises()
        expect(router.currentRoute.value.name).toBe("container")
        expect(router.currentRoute.value.params).toEqual({name: "alpha"})
        card.unmount()
    })

    it("keeps the view items reachable when commands are disabled", async () => {
        const {card} = await mountCard("Running", true)
        await card.get('[aria-label="Actions for alpha"]').trigger("click")
        await flushPromises()
        expect(getByRole(document.body, "menuitem", {name: "Files"})).toBeTruthy()
        card.unmount()
    })
})

describe("Token display", () => {
    it("formats known totals accessibly and hides unknown totals", () => {
        const card = render({...row, card: {...row.card!, fresh_tokens: 1200000}})
        expect(card.get('[aria-label="Fresh tokens 1200000"]').text()).toBe('1.2Mtok')
        card.unmount()
        const unknown = render({...row, card: {...row.card!, fresh_tokens: null}})
        expect(unknown.text()).not.toContain('tok')
        unknown.unmount()
    })
})

describe("Context display", () => {
    it("provides visible warning words for monochrome display", () => {
        for (const [level, figure, word] of [['warning', '143k 71%', 'Warn'], ['optimize', '300k 30%', 'Optimize'], ['pressure', '900k 90%', 'Pressure'], ['optimizeNoWindow', '320k', 'Optimize']] as const) {
            const card = render({...row, card: {...row.card!, context: CONTEXT_SAMPLES[level]}})
            const metric = card.get('.fixed-context')
            expect(metric.text()).toBe(`${figure}${word}`)
            expect(metric.attributes('data-level')).toBe(CONTEXT_SAMPLES[level].context_urgency)
            card.unmount()
        }
        const calm = render({...row, card: {...row.card!, context: CONTEXT_SAMPLES.normal}})
        expect(calm.get('.fixed-context').text()).toBe('124k 62%')
        calm.unmount()
    })
    it("shows the fullest context with an accessible warning", () => {
        const card = render({...row, card: {...row.card!, context: CONTEXT_SAMPLES.warning}})
        expect(card.get('[aria-label="Context 143k, 71 percent, Warn: reached the 70% warning limit"]').text()).toContain('143k 71%')
        card.unmount()
    })
})

describe("ContainerCard navigation", () => {
    const panel = () => document.querySelector<HTMLElement>('[data-container-panel="alpha"]')
    async function mountAt(path: string, options: {dashboard?: Dashboard; value?: ContainerRow; prefix?: string} = {}) {
        const router = stubRouter()
        await router.push(path)
        await router.isReady()
        const card = mount(ContainerCard, {props: {row: options.value ?? row, prefix: options.prefix}, attachTo: document.body, global: {
            plugins: [router], ...(options.dashboard ? {provide: {[DASHBOARD as symbol]: options.dashboard}} : {}),
        }})
        await flushPromises()
        return {card, router}
    }
    function liveDashboard() {
        let handlers!: SocketHandlers
        const send = vi.fn<(message: ClientMessage) => void>()
        const dashboard = new Dashboard(h => { handlers = h; return {start() {}, stop() {}, send} })
        dashboard.start()
        handlers.onConnectionChange?.(true)
        const detailsRequests = () => send.mock.calls.map(([message]) => message).filter(message => message.type === 'container_details')
        return {dashboard, send, detailsRequests, handlers: () => handlers}
    }

    it("opens no popup and requests nothing on hover, however long", async () => {
        vi.useFakeTimers()
        vi.stubGlobal('matchMedia', vi.fn((query: string) => ({matches: query === '(pointer: fine)', addEventListener() {}, removeEventListener() {}})))
        const {dashboard, detailsRequests} = liveDashboard()
        const {card} = await mountAt('/', {dashboard})
        await card.trigger('pointerenter', {pointerType: 'mouse'})
        await card.trigger('pointermove', {pointerType: 'mouse'})
        await vi.advanceTimersByTimeAsync(400)
        await card.trigger('pointermove', {pointerType: 'mouse'})
        await vi.advanceTimersByTimeAsync(2000)
        expect(document.querySelector('[role="dialog"]')).toBeNull()
        expect(detailsRequests()).toEqual([])
        card.unmount()
        dashboard.stop()
    })
    it("has no status ring or other separate details trigger", async () => {
        const {card} = await mountAt('/')
        expect(card.find('.ring').exists()).toBe(false)
        expect(card.find('[aria-label^="Show details for"]').exists()).toBe(false)
        card.unmount()
    })
    it("navigates directly to the container view without a side panel or card details request", async () => {
        const {dashboard, detailsRequests} = liveDashboard()
        const {card, router} = await mountAt('/', {dashboard})
        await card.get('a.list-row-link').trigger('click')
        await flushPromises()
        expect(router.currentRoute.value.name).toBe('container')
        expect(router.currentRoute.value.params).toEqual({name: 'alpha'})
        expect(router.currentRoute.value.query).toEqual({})
        expect(panel()).toBeNull()
        expect(detailsRequests()).toEqual([])
        card.unmount()
        dashboard.stop()
    })
    it("ignores legacy panel query parameters", async () => {
        const {card} = await mountAt('/?details=alpha')
        expect(panel()).toBeNull()
        card.unmount()
    })
    it("opens the container from a plain status chip", async () => {
        const {card, router} = await mountAt('/', {value: {...row, state: 'Stopped'}})
        await card.get('[aria-label="Stopped"i]').trigger('click')
        await flushPromises()
        expect(router.currentRoute.value.name).toBe('container')
        expect(router.currentRoute.value.params).toEqual({name: 'alpha'})
        card.unmount()
    })
    it("does not navigate for a click that selects", async () => {
        const {card, router} = await mountAt('/')
        await card.setProps({selectionEnabled: true, selecting: true})
        await card.get('a.list-row-link').trigger('click')
        await flushPromises()
        expect(router.currentRoute.value.path).toBe('/')
        expect(card.emitted('select')).toHaveLength(1)
        card.unmount()
    })
})

describe("ContainerCard session links", () => {
    const linked: ContainerRow = {...row, card: {...row.card!, sessions: [
        {agent: "claude", state: "waiting", activity_age_seconds: 300, session_id: "s-wait"},
        {agent: "claude", state: "busy", activity_age_seconds: 10, session_id: "s-busy"},
        {agent: "claude", state: "idle", activity_age_seconds: 20},
    ]}}
    async function mountCard(prefix?: string) {
        const router = stubRouter()
        await router.push('/')
        await router.isReady()
        const card = mount(ContainerCard, {props: {row: linked, prefix}, attachTo: document.body, global: {plugins: [router]}})
        await flushPromises()
        return {card, router}
    }
    it("opens a pill's session on click, not the container view", async () => {
        const {card, router} = await mountCard("work")
        const link = card.findAll('a').find(a => a.find('.session-pill[data-state="busy"]').exists())!
        await link.trigger('click')
        await flushPromises()
        expect(router.currentRoute.value.name).toBe('session')
        expect(router.currentRoute.value.params).toEqual({prefix: 'work', agent: 'claude', sessionId: 's-busy'})
        expect(router.currentRoute.value.query.details).toBeUndefined()
        card.unmount()
    })
    it("leaves a pill without a session id, or a card without a repository, unlinked", async () => {
        const {card} = await mountCard("work")
        expect(card.findAll('a:has(.session-pill)')).toHaveLength(2)
        card.unmount()
        const bare = await mountCard()
        expect(bare.card.findAll('a:has(.session-pill)')).toHaveLength(0)
        expect(bare.card.findAll('.session-pill')).toHaveLength(3)
        bare.card.unmount()
    })
})

it('compact running card retains an inert running status even without sessions', () => {
    const card = mount(ContainerCard, {props: {row: {...row, state: 'Running', card: {...row.card!, sessions: []}}, prefix: 'work', compact: true}, global: {plugins: [stubRouter()]}})
    expect(card.find('[data-status="running"]').exists()).toBe(true)
    expect(card.findAll('a:not([aria-hidden])').map(link => link.attributes('href')))
        .toEqual(['/containers/alpha', '/containers/alpha?section=activity', '/containers/alpha?section=activity'])
    expect(card.findAll('button')).toHaveLength(0)
    card.unmount()
})

it("compact card exposes its PR and session as independent links", () => {
    const value: ContainerRow = {...row, card: {...row.card!, sessions: [{...row.card!.sessions[0], session_id: 's1'}], pr: {number: 42, state: 'open', slug: 'owner/repo'}}}
    const card = mount(ContainerCard, {props: {row: value, prefix: 'work', compact: true}, global: {plugins: [stubRouter()]}})
    expect(card.get('[aria-label^="Pull request 42"]').element.tagName).toBe('A')
    expect(card.get('a:has(.session-pill)').attributes('href')).toBe('/repos/work/sessions/one/s1')
    card.unmount()
})

it("compact card opens the full nested action menu and emits only after a command", async () => {
    const dashboard = new Dashboard(() => ({start() {}, stop() {}, send() {}}))
    dashboard.state.actionMenus = {alpha: [{label: 'Repository', items: [{id: 'repo-action', label: 'Repository command', section: '', danger: false}]}]}
    const router = stubRouter()
    await router.push('/')
    const card = mount(ContainerCard, {props: {row, compact: true}, attachTo: document.body, global: {plugins: [router], provide: {[DASHBOARD]: dashboard}}})
    await card.get('[aria-label="Actions for alpha"]').trigger('click')
    await flushPromises()
    expect(card.emitted('navigate')).toBeUndefined()
    const repository = getByRole(document.body, 'menuitem', {name: /Repository/})
    repository.dispatchEvent(new MouseEvent('pointermove', {bubbles: true}))
    repository.click()
    await flushPromises()
    getByRole(document.body, 'menuitem', {name: 'Repository command'}).click()
    await flushPromises()
    expect(card.emitted('navigate')).toHaveLength(1)
    card.unmount()
})

it("compact card has no controls without a menu, a session link or a PR", () => {
    const card = mount(ContainerCard, {props: {row: {...row, state: 'Stopped'}, prefix: 'work', compact: true}, global: {plugins: [stubRouter()]}})
    expect(card.findAll('button:not([data-pill-more])')).toHaveLength(0)
    expect(card.findAll(':not([data-folded]) > .session-pill')).toHaveLength(1)
    expect(card.find('[data-status="stopped"]').exists()).toBe(true)
    card.unmount()
})

describe("ContainerCard", () => {
    it.each([undefined, []])('shows current values without sparkline controls for missing history', history => {
        const card = render({...row, card: {...row.card!, cpu: {...row.card!.cpu, percent: 42}, history}})
        expect(card.get('[aria-label^="CPU 42%: normal load"]').text()).toContain('42%')
        expect(card.find('[aria-label^="CPU history"]').exists()).toBe(false)
        card.unmount()
    })
    it.each([["waiting", "waiting for you"], ["busy", "working"], ["idle", "idle"], ["shell", "shell"], ["error:quota", "API error: quota"], ["mystery", "mystery"]])("words %s in its pill's label", (agent, label) => {
        const card = render({...row, agent, card: {...row.card!, sessions: [{agent: 'one', state: agent, activity_age_seconds: 1}]}})
        expect(card.get(".session-pill").attributes("aria-label")).toBe(`one: ${label}, 1s`)
    })
    it("describes the container link with its full name, phase and sessions", () => {
        const card = render({...row, name: "work-alpha", state: "Stopped"})
        expect(card.get('a[aria-label="alpha"]').attributes("aria-description")).toBe("work-alpha\nstopped\none: waiting for you, 5m\ntwo: working, 10s")
    })
    it("provides words for load states independently of their colour", () => {
        const card = render({...row, card: {...row.card!, cpu: {...row.card!.cpu, percent: 380, load_level: "hi"}, memory: {...row.card!.memory, used_bytes: 1024, load_level: "mid"}}})
        expect(card.get('[aria-label^="CPU 380%: high load"]').text()).toContain('High')
        expect(card.get('[aria-label^="Memory 1 KiB: moderate load"]').text()).toContain('Med')
    })
    it("shows labelled optional facts and hides absent ones", () => {
        const empty = render(row)
        expect(empty.find('[aria-label^="Pull request"]').exists()).toBe(false)
        expect(empty.find('[aria-label$="unread inbox messages"]').exists()).toBe(false)
        const full = render({...row, card: {...row.card!, pr: {number: 42, state: "draft"}, inbox_unread: 3, warnings: [{kind: "conflict", label: "Conflict"}], network: "loose"}})
        expect(full.get('[aria-label="Pull request 42: draft"]').text()).toContain("42")
        expect(full.find('[aria-label="3 unread inbox messages"]').exists()).toBe(true)
        expect(full.find('[aria-label="Conflict"]').exists()).toBe(true)
    })
    it('uses resource-specific bundled symbols for CPU and memory', () => {
        const card = render(row)
        expect(card.get('[aria-label^="CPU "]').findComponent({name: 'Icon'}).props('name')).toBe('cpu')
        expect(card.get('[aria-label^="Memory "]').findComponent({name: 'Icon'}).props('name')).toBe('memory')
    })
    it("reports unavailable metrics and git counts without inventing zeroes", () => {
        const card = render(row)
        expect(card.get('[aria-label^="CPU unknown: load unavailable"]').text()).toContain("?")
        expect(card.get('[aria-label^="Memory ?: load unavailable"]').text()).toContain("?")
        expect(card.get('[aria-label="Git: ahead unavailable, behind unavailable"]').text()).toContain("↑?↓?")
    })
})

describe("Sync indicator", () => {
    const git = (extra: Partial<NonNullable<ContainerRow["card"]>["git"]>) =>
        render({...row, card: {...row.card!, git: {ahead: 3, behind: 1, ...extra}}})
    it.each([
        ["host", "call-split", "vs host branch dev"],
        ["orchestrator", "hub", "vs orchestrator orch"],
        ["pr", "merge", "vs PR #7 head"],
    ] as const)("names a %s target with its icon, counts, diff and ref tooltip", (target, icon, ref) => {
        const card = git({target, fallback: false, diff: "+120 -4", ref_label: ref})
        const sync = card.get('[data-sync]')
        expect(sync.attributes("data-sync")).toBe(target)
        expect(sync.attributes("aria-label")).toBe(`Git ${ref}: ahead 3, behind 1, diff +120 -4`)
        expect(sync.findComponent({name: 'Icon'}).props('name')).toBe(icon)
        expect(sync.get('.git-ahead').text()).toBe("↑3")
        expect(sync.get('.git-behind').text()).toBe("↓1")
        expect(sync.get('.signed-delta').text()).toBe("+120−4")
        expect(sync.attributes("data-fallback")).toBeUndefined()
        card.unmount()
    })
    it("shows a clean diff as known zeroes", () => {
        const card = git({target: "host", diff: "clean", ref_label: "vs host branch dev"})
        expect(card.get('[data-sync] .signed-delta').text()).toBe("+0−0")
        card.unmount()
    })
    it("marks a host branch standing in for the preferred target as a fallback", () => {
        const ref = "vs host branch main (orchestrator orch not running or not seen yet)"
        const card = git({target: "orchestrator", fallback: true, diff: "+1 -1", ref_label: ref})
        const sync = card.get('[data-sync]')
        expect(sync.attributes("data-fallback")).toBe("true")
        expect(sync.findComponent({name: 'Icon'}).props('name')).toBe("hub")
        expect(sync.get('.sync-fallback').text()).toBe("?")
        expect(sync.attributes("aria-label")).toContain(ref)
        card.unmount()
    })
})

describe("One standard card", () => {
    const fields = ["agent", "agent_timeline", "tokens", "context", "cpu", "memory", "git", "pr", "inbox", "warnings", "network", "metadata"]
        .map(name => ({name, label: name, popup_default: true}))
    const busy: ContainerRow = {...row, phase: "failed", card: {...row.card!,
        context: CONTEXT_SAMPLES.normal, fresh_tokens: 812000, inbox_unread: 2, network: "loose",
        git: {ahead: 4, behind: 0, target: "pr", diff: "+12 -3", ref_label: "vs PR #42 head"},
        pr: {number: 42, state: "open", slug: "acme/widgets"}, warnings: [{kind: "failed_job", label: "Failed job"}],
        exceptions: {loose: true, loose_seconds_left: 600, egress: [], mounts: []},
        history: [{at: "2026-01-01T00:00:00Z", cpu_percent: 1, memory_bytes: 1, agent_state: "busy"},
            {at: "2026-01-01T00:00:10Z", cpu_percent: 1, memory_bytes: 1, agent_state: "waiting"}]}}

    it("draws every field whatever the panel shows or an old card hid", async () => {
        let handlers!: SocketHandlers
        const dashboard = new Dashboard(h => { handlers = h; return {start() {}, stop() {}, send() {}} })
        dashboard.start()
        const card = mount(ContainerCard, {props: {row: busy}, global: {
            plugins: [createAppRouter(createMemoryHistory())], provide: {[DASHBOARD as symbol]: dashboard}}})
        await flushPromises()
        const before = card.html()
        expect(card.findAll(".session-pill").length).toBeGreaterThan(0)
        expect(card.find('[data-status="failed"]').exists()).toBe(true)
        expect(card.find('[aria-label="Failed job"]').exists()).toBe(true)
        expect(card.find("[data-exceptions]").exists()).toBe(true)
        expect(card.get("[data-sync]").attributes("data-sync")).toBe("pr")
        expect(card.find('[aria-label^="Agent timeline"]').exists()).toBe(false)
        for (const popup of [null, [], ["metadata", "agent_timeline"]]) {
            // A card selection and sync override as sent before they were retired.
            const legacy = {card: [], sync: "host"}
            handlers.onMessage({type: "card_settings", v: PROTOCOL_VERSION, fields, popup, ...legacy})
            await flushPromises()
            expect(card.html()).toBe(before)
        }
        card.unmount()
        dashboard.stop()
    })
})

describe("Fixed card slots", () => {
    const full: ContainerRow = {...row, orchestrator: true, child_count: 2, card: {...row.card!,
        context: CONTEXT_SAMPLES.normal, fresh_tokens: 812000,
        cpu: {percent: 12, limit_cores: null, load_level: "ok"}, memory: {used_bytes: 1048576, limit_bytes: null, load_level: "ok"},
        git: {ahead: 4, behind: 0, target: "pr", diff: "+12 -3", ref_label: "vs PR #42 head"},
        pr: {number: 42, state: "open"}, inbox_unread: 2, warnings: [], network: "loose"}}
    const bare: ContainerRow = {...row, name: "beta", cells: ["beta"], agent: null, state: "Stopped", card: {...row.card!, sessions: [],
        git: {ahead: null, behind: null}, pr: null, inbox_unread: null, warnings: [], network: null}}
    it("keeps each field in the same place on cards with different data", () => {
        const a = render(full), b = render(bare)
        const shape = (card: ReturnType<typeof render>) => card.findAll('[role="group"]').map(group =>
            [group.attributes("aria-label"), group.element.childElementCount])
        expect(shape(a)).toEqual([["Access", 2], ["Git", 1], ["Usage", 2], ["Card indicators", 6]])
        expect(shape(b)).toEqual(shape(a))
        const usage = a.get('[role="group"][aria-label="Usage"]')
        expect(usage.get('[aria-label^="Context"]').text()).toContain("62%")
        expect(usage.get('[aria-label="Fresh tokens 812000"]').text()).toBe("812ktok")
        expect(usage.find('[aria-label^="CPU 12%"]').exists()).toBe(true)
        expect(usage.find('[aria-label^="Memory 1 MiB"]').exists()).toBe(true)
        expect(a.get('[role="group"][aria-label="Card indicators"]').find('[aria-label="2 unread inbox messages"]').exists()).toBe(true)
        expect(b.get('[role="group"][aria-label="Card indicators"]').text()).toBe("")
        expect(b.get('[aria-label="No session context"]').text()).toBe("ctx —")
    })

    it("emphasises only the orchestrator card", () => {
        const orchestrator = render(full)
        expect(orchestrator.classes()).toContain("orchestrator")
        expect(orchestrator.get(".heading").text()).toMatch(/^⎈\s*alpha/)
        const child = mount(ContainerCard, {props: {row: {...bare, child: {orchestrator: "alpha-orch", orchestrator_short_name: "orch", state: "working", runner: null}}, childMarker: true},
            global: {plugins: [createAppRouter(createMemoryHistory())]}})
        expect(child.classes()).not.toContain("orchestrator")
        expect(child.text()).not.toContain("⎈")
        expect(render(bare).classes()).not.toContain("orchestrator")
    })

    it("always shows the pull request as a state-coloured GitHub link", () => {
        const withPr = (state: "open" | "draft" | "merged" | "closed" | null, slug: string | null | undefined = "acme/widgets"): ContainerRow =>
            ({...full, card: {...full.card!, pr: {number: 42, state, slug}}})
        for (const state of ["open", "draft", "merged", "closed"] as const) {
            const link = render(withPr(state)).get('a[aria-label^="Pull request 42"]')
            expect(link.attributes("href")).toBe("https://github.com/acme/widgets/pull/42")
            expect(link.get(".pr").attributes("data-pr-state")).toBe(state)
            expect(link.text()).toContain("#42")
        }
        // Without a slug there is no URL: the number stays, unlinked.
        const unlinked = render(withPr("open", null))
        expect(unlinked.find('a[aria-label^="Pull request"]').exists()).toBe(false)
        expect(unlinked.get(".pr").text()).toContain("#42")
        expect(render(bare).find(".pr").exists()).toBe(false)
    })

    it.each([{ctrlKey: true}, {metaKey: true}, {shiftKey: true}, {ctrlKey: true, altKey: true}])("leaves a %o click on the card PR link to the browser", modifier => {
        const card = mount(ContainerCard, {props: {row: {...full, card: {...full.card!, pr: {number: 42, state: "open", slug: "acme/widgets"}}}, selectionEnabled: true}, global: {plugins: [createAppRouter(createMemoryHistory())]}, attachTo: document.body})
        const event = new MouseEvent("click", {bubbles: true, cancelable: true, ...modifier})
        card.get('a[aria-label^="Pull request"]').element.dispatchEvent(event)
        expect(event.defaultPrevented).toBe(false)
        expect(card.emitted("select")).toBeUndefined()
    })

    it.each([{ctrlKey: true}, {metaKey: true}, {shiftKey: true}])("still selects on a %o click outside links on a card", modifier => {
        const card = mount(ContainerCard, {props: {row: {...full, card: {...full.card!, pr: {number: 42, state: "open", slug: "acme/widgets"}}}, selectionEnabled: true}, global: {plugins: [createAppRouter(createMemoryHistory())]}, attachTo: document.body})
        const event = new MouseEvent("click", {bubbles: true, cancelable: true, ...modifier})
        card.get(".list-row").element.dispatchEvent(event)
        expect(event.defaultPrevented).toBe(true)
        expect(card.emitted("select")).toHaveLength(1)
    })

    it("marks an orchestrator and an unlisted orchestrator's child with icons", () => {
        const orchestrator = render(full)
        expect(orchestrator.get('a[aria-label="alpha"]').attributes("aria-description")).toContain("Orchestrator")
        expect(orchestrator.get('[data-role-icon]').text()).toBe("⎈")
        const child = mount(ContainerCard, {props: {row: {...bare, child: {orchestrator: "alpha-orch", orchestrator_short_name: "orch", state: "working", runner: null}}, childMarker: true},
            global: {plugins: [createAppRouter(createMemoryHistory())]}})
        expect(child.get('a[aria-label="alpha"]').attributes("aria-description")).toContain("Child of orch\nState: working")
        expect(child.get('[data-role-icon]').findComponent({name: "Icon"}).props("name")).toBe("child")
        expect(render(bare).find('[data-role-icon]').exists()).toBe(false)
    })
})

describe("Session pills on the title row (protocol samples)", () => {
    const sample = (page: keyof typeof samples.front_pages, name: string) =>
        (samples.front_pages[page] as {repos: {containers: ContainerRow[]}[]}).repos[0]!.containers.find(c => c.name === name)!
    it("shows exactly one status pill for one busy session, with no duplicate status chip", () => {
        const card = render(sample("agent_sessions", "work-one"))
        const pills = card.findAll(".session-pill")
        expect(pills).toHaveLength(1)
        expect(pills[0]!.attributes("data-state")).toBe("busy")
        expect(pills[0]!.text()).toBe("●1m")
        expect(card.findAllComponents(StatusChip)).toHaveLength(1)
        expect(card.text()).not.toContain("working")
    })
    it("renders one pill per session in urgency order with the terminal's glyphs; words only in labels", () => {
        const card = render(sample("agent_sessions", "work-many"))
        const pills = card.findAll(".session-pill")
        expect(pills.map(p => p.get(".session-pill-glyph").text()).join("")).toBe("✖◆●◐○○")
        expect(pills.map(p => p.get(".session-pill-age").text())).toEqual(["3m", "6m", "2m", "5m", "4m", "1h"])
        expect(pills.map(p => p.attributes("aria-label"))).toEqual([
            "claude: API error: quota, 3m", "claude: waiting for you, 6m", "claude: working, 2m",
            "claude: shell, 5m", "claude: idle, 4m", "claude: idle, 1h"])
        expect(pills.map(p => p.attributes("data-recent") ?? null)).toEqual([null, null, null, null, "true", null])
        expect(card.get(".pills").text()).not.toMatch(/waiting|working|idle|shell|error/)
    })
    it("marks each session's cooling or cold prompt cache on its pill, nothing when warm", () => {
        const card = render(sample("cache_sessions", "work-cache"))
        const pills = card.findAll(".session-pill")
        expect(pills.map(p => p.find(".session-pill-marker").exists() ? p.get(".session-pill-marker").text() : "")).toEqual(["⧗", "", "❆"])
        expect(card.find('[aria-label="claude: waiting for you, 4m; prompt cache cooling, last model call 4m 12s ago"]').exists()).toBe(true)
        expect(card.find('[aria-label="claude: idle, 40m; prompt cache cold, last model call 40m 0s ago"]').exists()).toBe(true)
    })
    it("always shows the phase, stopped or running, in the same place", () => {
        const stopped = render(sample("stopped_and_running", "work-main"))
        const chip = stopped.get('[data-status="stopped"]')
        expect(chip.text()).toBe("")
        expect(chip.attributes("aria-label")).toBe("stopped")
        const running = render(sample("stopped_and_running", "work-next"))
        expect(running.get('[data-phase-target]').attributes("aria-label")).toBe("running")
        expect(running.get('[data-phase-target]').element.tagName).toBe("SPAN")
    })
    it("gives a running card an icon-only status that opens its lifecycle actions", async () => {
        const dashboard = new Dashboard(() => ({start() {}, stop() {}, send() {}}))
        dashboard.state.actionMenus = {[row.name]: [{label: "Lifecycle", icon: "lifecycle", items: [{id: "stop", label: "Stop", section: "", danger: false, icon: "stop"}]}]}
        const card = mount(ContainerCard, {props: {row}, attachTo: document.body, global: {plugins: [createAppRouter(createMemoryHistory())], provide: {[DASHBOARD]: dashboard}}})
        const status = card.get('[data-status-menu][aria-label="running, lifecycle of alpha"]')
        expect(status.text()).toBe("")
        await status.trigger("click")
        await flushPromises()
        expect([...document.body.querySelectorAll('[role="menuitem"]')].map(el => el.textContent?.trim())).toEqual(["Stop"])
        card.unmount()
    })
    it.each(["Frozen", "Stopped"])("shows the %s state, being not Running", state => {
        expect(render({...row, state}).find(`[data-status="${state.toLowerCase()}"]`).exists()).toBe(true)
    })
    it("shows a row phase such as booting even while Running", () => {
        expect(render({...row, phase: "booting"}).find('[data-status="booting"]').exists()).toBe(true)
    })
    it("explains the short name with the full one", () => {
        const card = render(sample("agent_sessions", "work-many"))
        expect(card.get('a[aria-label="many"]').attributes("aria-description")).toMatch(/^work-many\n/)
        expect(card.get(".name").text()).toBe("many")
    })
    it("distinguishes the states by glyph in the e-ink profile", () => {
        const card = mount(ContainerCard, {props: {row: sample("agent_sessions", "work-many")}, attrs: {"data-profile": "eink"}, global: {plugins: [createAppRouter(createMemoryHistory())]}})
        expect(new Set(card.findAll(".session-pill-glyph").map(g => g.text())).size).toBe(5)
    })
    it("draws no resource sparkline on the card", () => {
        const card = render({...row, card: {...row.card!, history: [{at: "2026-11-27T12:00:00Z", agent_state: "busy", cpu_percent: 10, memory_bytes: 1}]}})
        expect(card.find('[aria-label^="CPU history"]').exists()).toBe(false)
        expect(card.findComponent({name: "ResourceSparkline"}).exists()).toBe(false)
    })
})

describe("Container card targets", () => {
    const withHistory: ContainerRow = {...row, card: {...row.card!, cpu: {percent: 40, limit_cores: 2, load_level: "ok"}, memory: {used_bytes: 1048576 * 200, limit_bytes: 1048576 * 1024, load_level: "ok"},
        history: [{at: "2026-12-01T10:00:00Z", cpu_percent: 10, memory_bytes: 1048576 * 100}, {at: "2026-12-01T10:00:30Z", cpu_percent: 40, memory_bytes: 1048576 * 200}]}}
    const busy: ContainerRow = {...withHistory, orchestrator: true, child_count: 2, active_child_count: 1, card: {...withHistory.card!,
        sessions: [{agent: "claude", state: "busy", activity_age_seconds: 1, session_id: "s1", context: CONTEXT_SAMPLES.normal}, {agent: "claude", state: "idle", activity_age_seconds: 9, session_id: "s2"}],
        context: CONTEXT_SAMPLES.normal, fresh_tokens: 500, pr: {number: 42, state: "open", slug: "o/r"}, inbox_unread: 1, network: "loose",
        warnings: [{kind: "conflict", label: "Conflict"}, {kind: "failed_job", label: "Failed job"}],
        exceptions: {loose: true, loose_seconds_left: 600, egress: ["pypi.org"], mounts: []}}}
    async function mountCard(value: ContainerRow, props: Record<string, unknown> = {}) {
        const router = stubRouter()
        await router.push("/")
        const dashboard = new Dashboard(() => ({start() {}, stop() {}, send() {}}))
        dashboard.state.actionMenus = {alpha: [{label: "Lifecycle", icon: "lifecycle", items: [{id: "stop", label: "Stop", section: "", danger: false, icon: "stop"}]}]}
        const wrapper = mount(ContainerCard, {props: {row: value, prefix: "repo", ...props}, attachTo: document.body, global: {plugins: [router], provide: {[DASHBOARD]: dashboard}}})
        await flushPromises()
        return {wrapper, router}
    }

    it("puts every live fact in a named target, with no control inside another and no native tooltip", async () => {
        const {wrapper} = await mountCard(busy)
        const targets = wrapper.findAll("[data-card-target]:not([data-folded])")
        expect(targets.map(target => target.attributes("aria-label"))).toEqual([
            "running, lifecycle of alpha", "alpha", "claude: working, 1s", "More sessions in alpha", "Actions for alpha",
            "2 exceptions: network loose, 10 min left; extra egress: pypi.org", "Loose network", "1 extra egress entry",
            "Git: ahead unavailable, behind unavailable", "Context 124k, 62 percent, Normal", "Fresh tokens 500",
            "CPU 40%: normal load", "Memory 200 MiB: normal load",
            "Pull request 42: open", "Conflict", "Failed job", "1 of 2 children active", "1 unread inbox message"])
        for (const target of targets) expect(target.find("a, button, [tabindex]").exists(), target.attributes("aria-label")).toBe(false)
        const controls = wrapper.findAll("a, button, [tabindex]").filter(control => !control.element.matches("[data-card-target], .list-row-link"))
        expect(controls).toEqual([])
        expect(wrapper.findAll("[title]")).toEqual([])
        wrapper.unmount()
    })
    it("offers an action only where there is one", async () => {
        const {wrapper} = await mountCard(busy)
        const inert = wrapper.findAll("[data-card-target]:not([data-interactive], [data-folded])").map(target => target.attributes("aria-label"))
        expect(inert).toEqual(["Loose network", "1 extra egress entry", "Git: ahead unavailable, behind unavailable", "Fresh tokens 500",
            "Conflict", "Failed job", "1 of 2 children active", "1 unread inbox message"])
        wrapper.unmount()
    })
    it("leaves a click on a part without an action to the card, once", async () => {
        const {wrapper, router} = await mountCard(busy)
        const push = vi.spyOn(router, "push")
        await wrapper.get('[aria-label="Loose network"]').trigger("click")
        await flushPromises()
        expect(router.currentRoute.value.fullPath).toBe("/containers/alpha")
        expect(push).toHaveBeenCalledTimes(1)
        expect(wrapper.emitted("navigate")).toHaveLength(1)
        wrapper.unmount()
    })
    it("opens a part's own destination once, not the card's", async () => {
        const {wrapper, router} = await mountCard(busy)
        const push = vi.spyOn(router, "push")
        await wrapper.get('[aria-label="claude: working, 1s"]').trigger("click")
        await flushPromises()
        expect(router.currentRoute.value.fullPath).toBe("/repos/repo/sessions/claude/s1")
        expect(push).toHaveBeenCalledTimes(1)
        expect(wrapper.emitted("navigate")).toHaveLength(1)
        wrapper.unmount()
    })
    it("keeps the body's link out of the tab order and the accessibility tree", async () => {
        const {wrapper} = await mountCard(busy)
        const surface = wrapper.get("a.list-row-link")
        expect([surface.attributes("tabindex"), surface.attributes("aria-hidden"), surface.attributes("href")]).toEqual(["-1", "true", "/containers/alpha"])
        wrapper.unmount()
    })
    it("previews a resource's history after a plain 650 ms hover and hides it on leave", async () => {
        vi.useFakeTimers()
        const {wrapper} = await mountCard(withHistory)
        await vi.advanceTimersByTimeAsync(1)
        const memory = wrapper.get('[data-resource-action="memory"]')
        await memory.trigger("pointerenter", {pointerType: "mouse"})
        await vi.advanceTimersByTimeAsync(649)
        expect(document.querySelector("[data-metric-popover]")).toBeNull()
        await vi.advanceTimersByTimeAsync(1)
        expect(document.querySelector('[data-metric-popover="memory"] figure')).not.toBeNull()
        await memory.trigger("pointerleave", {pointerType: "mouse"})
        expect(document.querySelector("[data-metric-popover]")).toBeNull()
        wrapper.unmount()
    })
    it("inspects on a touch long press without opening anything", async () => {
        vi.useFakeTimers()
        const {wrapper, router} = await mountCard(withHistory, {selectionEnabled: true})
        await vi.advanceTimersByTimeAsync(1)
        const cpu = wrapper.get('[data-resource-action="cpu"]')
        const touch = {pointerType: "touch", pointerId: 1, button: 0, isPrimary: true}
        await cpu.trigger("pointerdown", touch)
        await vi.advanceTimersByTimeAsync(700)
        expect(document.querySelector('[data-metric-popover="cpu"]')).not.toBeNull()
        await cpu.trigger("pointerup", touch)
        await cpu.trigger("click")
        await vi.advanceTimersByTimeAsync(1)
        expect(router.currentRoute.value.fullPath).toBe("/")
        expect(wrapper.emitted("navigate")).toBeUndefined()
        expect(wrapper.emitted("select")).toBeUndefined()
        wrapper.unmount()
    })
    it("selects, and opens nothing, from any part while cards are being selected", async () => {
        const {wrapper, router} = await mountCard(busy, {selectionEnabled: true, selecting: true})
        for (const name of ["Loose network", "CPU 40%: normal load", "alpha"]) await wrapper.get(`[aria-label="${name}"]`).trigger("click")
        await flushPromises()
        expect(wrapper.emitted("select")).toHaveLength(3)
        expect(router.currentRoute.value.fullPath).toBe("/")
        expect(wrapper.emitted("navigate")).toBeUndefined()
        wrapper.unmount()
    })
    it("opens the menu from the reader card's body and inert parts, and a part's own link elsewhere", async () => {
        const {wrapper, router} = await mountCard(busy, {reader: true, menuOpen: false, "onUpdate:menuOpen": () => {}})
        expect(wrapper.find("a.list-row-link").exists()).toBe(false)
        await wrapper.get('[aria-label="Loose network"]').trigger("click")
        expect(wrapper.emitted("update:menuOpen")).toEqual([[true]])
        await wrapper.get('[role="group"][aria-label="Card indicators"]').trigger("click")
        expect(wrapper.emitted("update:menuOpen")).toHaveLength(2)
        await wrapper.get('[data-resource-action="cpu"]').trigger("click")
        await flushPromises()
        expect(wrapper.emitted("update:menuOpen")).toHaveLength(2)
        expect(router.currentRoute.value.fullPath).toBe("/containers/alpha?section=activity")
        wrapper.unmount()
    })
})
