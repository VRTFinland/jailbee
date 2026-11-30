import {flushPromises, mount} from "@vue/test-utils"
import {describe, expect, it, vi, afterEach} from "vitest"
import {Dashboard, DASHBOARD} from "../../dashboard"
import type {SocketHandlers} from "../../socket"
import {createMemoryHistory, createRouter} from "vue-router"
import {createAppRouter} from "../../router"
import {PROTOCOL_VERSION, type ClientMessage, type ContainerRow} from "../../protocol"
import ContainerCard from "./ContainerCard.vue"
import StatusChip from "./StatusChip.vue"
import SettingsPanel from "../SettingsPanel.vue"
import {getByRole} from "@testing-library/dom"
import {MENU_SECTIONS} from "../../test-fixtures"
import samples from "../../test-data/protocol-samples.json"

const row: ContainerRow = {
    name: "alpha", agent: "waiting", state: "Running", phase: null,
    cells: ["alpha"], depth: 0, orchestrator: false, child_count: 0, child: null,
    card: {sessions: [{agent: "one", state: "waiting", activity_age_seconds: 300},
        {agent: "two", state: "busy", activity_age_seconds: 10}],
    cpu: {percent: null, limit_cores: null, load_level: "ok"},
    memory: {used_bytes: null, limit_bytes: null, load_level: "ok"}, git: {ahead: null, behind: null}},
}
function render(value: ContainerRow) {
    return mount(ContainerCard, {props: {row: value}, global: {plugins: [createAppRouter(createMemoryHistory())]}})
}

afterEach(() => { vi.useRealTimers(); vi.unstubAllGlobals(); document.body.innerHTML = "" })

describe("Container card files", () => {
    const sections = MENU_SECTIONS
    function menuItems(state: "Running" | "Stopped") {
        return [
            {id: "files", label: "Files", section: "Open", danger: false, icon: "files", view: "files" as const, ...(state === "Running" ? {} : {disabled: true})},
            {id: "sessions", label: "Sessions", section: "Open", danger: false, icon: "sessions", view: "sessions" as const},
            {id: "destroy", label: "Destroy", section: "Lifecycle", danger: true, icon: "destroy"},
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
        expect(card.get('[aria-label="Fresh tokens 1200000"]').text()).toBe('1.2M tok')
        card.unmount()
        const unknown = render({...row, card: {...row.card!, fresh_tokens: null}})
        expect(unknown.text()).not.toContain(' tok')
        unknown.unmount()
    })
})

describe("Context display", () => {
    it("provides visible warning words for monochrome display", () => {
        for (const [level, word] of [['warn', 'Warn'], ['high', 'High']] as const) {
            const card = render({...row, card: {...row.card!, context: {context_tokens: 160000, context_window: null, context_level: level}}})
            expect(card.get(`[aria-label="Context 160k, ${level}"]`).text()).toContain(word)
            card.unmount()
        }
    })
    it("shows the fullest context with an accessible warning", () => {
        const card = render({...row, card: {...row.card!, context: {context_tokens: 143000, context_window: 200000, context_level: 'warn'}}})
        // The fixed agent slot shows the percentage; the exact size stays in the label.
        expect(card.get('[aria-label="Context 143k, 72 percent, warn"]').text()).toContain('ctx 72%')
        expect(card.find('[aria-label="Context 143k, 72 percent, warn"]').exists()).toBe(true)
        card.unmount()
    })
})

describe("ContainerCard details", () => {
    it('maximizes details in the route and restores them on browser back', async () => {
        vi.stubGlobal('matchMedia', vi.fn(() => ({matches: false})))
        const router = createAppRouter(createMemoryHistory())
        await router.push('/')
        await router.isReady()
        const card = mount(ContainerCard, {props: {row}, attachTo: document.body, global: {plugins: [router]}})
        await card.get('button[aria-label="Show details for alpha"]').trigger('click')
        await flushPromises()
        ;(document.querySelector('[aria-label="Maximize container details"]') as HTMLButtonElement).click()
        await flushPromises()
        expect(router.currentRoute.value.query.details).toBe('alpha')
        expect(document.querySelector('[aria-label="Restore container details"]')).not.toBeNull()
        router.back()
        await vi.waitFor(() => expect(router.currentRoute.value.query.details).toBeUndefined())
        expect(document.querySelector('[aria-label="Maximize container details"]')).not.toBeNull()
        card.unmount()
    })
    it('opens the named container maximized from a reloaded route and Escape restores it', async () => {
        const router = createRouter({history: createMemoryHistory(), routes: [{path: '/', component: {template: '<div />'}}, {path: '/containers/:name', name: 'container', component: {template: '<div />'}}]})
        await router.push('/?details=alpha')
        await router.isReady()
        const card = mount(ContainerCard, {props: {row}, attachTo: document.body, global: {plugins: [router]}})
        await flushPromises()
        expect(document.querySelector('[aria-label="Restore container details"]')).not.toBeNull()
        document.dispatchEvent(new KeyboardEvent('keydown', {key: 'Escape', bubbles: true}))
        await flushPromises()
        expect(router.currentRoute.value.query.details).toBeUndefined()
        expect(document.querySelector('[aria-label="Maximize container details"]')).not.toBeNull()
        card.unmount()
    })
    it('keeps a hover-open popover while focus is inside and restores focus on dismissal', async () => {
        vi.useFakeTimers()
        vi.stubGlobal('matchMedia', vi.fn((query: string) => ({matches: query === '(pointer: fine)'})))
        const card = mount(ContainerCard, {props: {row}, attachTo: document.body, global: {plugins: [createAppRouter(createMemoryHistory())]}})
        await card.trigger('pointerenter', {pointerType: 'mouse'})
        await card.trigger('pointermove', {pointerType: 'mouse'})
        await vi.advanceTimersByTimeAsync(800)
        const close = document.querySelector('[aria-label="Close container details"]') as HTMLButtonElement
        close.focus()
        await card.trigger('pointerleave')
        await vi.advanceTimersByTimeAsync(250)
        expect(document.querySelector('[role="dialog"]')).not.toBeNull()
        close.click()
        await vi.advanceTimersByTimeAsync(0)
        expect(document.activeElement).toBe(card.get('button[aria-label="Show details for alpha"]').element)
        card.unmount()
    })
    it('does not open hover details for a card laid out under a resting pointer', async () => {
        vi.useFakeTimers()
        vi.stubGlobal('matchMedia', vi.fn((query: string) => ({matches: query === '(pointer: fine)'})))
        const card = mount(ContainerCard, {props: {row}, attachTo: document.body, global: {plugins: [createAppRouter(createMemoryHistory())]}})
        // A navigation that renders the card under a still pointer fires boundary events only.
        await card.trigger('pointerenter', {pointerType: 'mouse'})
        await vi.advanceTimersByTimeAsync(1600)
        expect(document.querySelector('[role="dialog"]')).toBeNull()
        await card.trigger('pointermove', {pointerType: 'mouse'})
        await vi.advanceTimersByTimeAsync(400)
        await card.trigger('pointermove', {pointerType: 'mouse'})
        await vi.advanceTimersByTimeAsync(400)
        expect(document.querySelector('[role="dialog"]')).not.toBeNull()
        ;(document.querySelector('[aria-label="Close container details"]') as HTMLButtonElement).click()
        await vi.advanceTimersByTimeAsync(0)
        await card.trigger('pointermove', {pointerType: 'mouse'})
        await vi.advanceTimersByTimeAsync(1600)
        expect(document.querySelector('[role="dialog"]')).toBeNull()
        card.unmount()
    })
    it('restores ring focus when an outside press closes a focused popover', async () => {
        vi.stubGlobal('matchMedia', vi.fn((query: string) => ({matches: query === '(pointer: fine)'})))
        const card = mount(ContainerCard, {props: {row}, attachTo: document.body, global: {plugins: [createAppRouter(createMemoryHistory())]}})
        const ring = card.get('button[aria-label="Show details for alpha"]')
        await ring.trigger('click')
        await flushPromises()
        ;(document.querySelector('[aria-label="Close container details"]') as HTMLButtonElement).focus()
        document.body.dispatchEvent(new Event('pointerdown', {bubbles: true}))
        await flushPromises()
        expect(document.querySelector('[role="dialog"]')).toBeNull()
        expect(document.activeElement).toBe(ring.element)
        card.unmount()
    })
    it('toggles the pressed ring off', async () => {
        const card = render(row)
        const ring = card.get('button[aria-label="Show details for alpha"]')
        await ring.trigger('click')
        expect(ring.attributes('aria-pressed')).toBe('true')
        await ring.trigger('click')
        expect(ring.attributes('aria-pressed')).toBe('false')
        card.unmount()
    })
    it('closes a hover-open popover after pointer leave despite focus in the row', async () => {
        vi.useFakeTimers()
        vi.stubGlobal('matchMedia', vi.fn((query: string) => ({matches: query === '(pointer: fine)'})))
        const card = mount(ContainerCard, {props: {row}, attachTo: document.body, global: {plugins: [createAppRouter(createMemoryHistory())]}})
        ;(card.get('a').element as HTMLAnchorElement).focus()
        await card.trigger('pointerenter', {pointerType: 'mouse'})
        await card.trigger('pointermove', {pointerType: 'mouse'})
        await vi.advanceTimersByTimeAsync(800)
        expect(document.querySelector('[role="dialog"]')).not.toBeNull()
        await card.trigger('pointerleave')
        await vi.advanceTimersByTimeAsync(250)
        expect(document.querySelector('[role="dialog"]')).toBeNull()
        card.unmount()
    })
    it('announces pinning and closes a keyboard-open popover when focus leaves', async () => {
        vi.stubGlobal('matchMedia', vi.fn((query: string) => ({matches: query === '(pointer: fine)'})))
        const card = mount(ContainerCard, {props: {row}, attachTo: document.body, global: {plugins: [createAppRouter(createMemoryHistory())]}})
        const ring = card.get('button[aria-label="Show details for alpha"]')
        ;(ring.element as HTMLButtonElement).focus()
        await flushPromises()
        expect(ring.attributes('aria-pressed')).toBe('false')
        ;(document.querySelector('[aria-label="Close container details"]') as HTMLButtonElement).focus()
        await flushPromises()
        expect(document.querySelector('[role="dialog"]')).not.toBeNull()
        ;(card.get('a').element as HTMLAnchorElement).focus()
        await flushPromises()
        expect(document.querySelector('[role="dialog"]')).not.toBeNull()
        ;(document.body as HTMLElement).focus()
        ;(card.get('a').element as HTMLAnchorElement).blur()
        await flushPromises()
        expect(document.querySelector('[role="dialog"]')).toBeNull()
        await ring.trigger('click')
        await flushPromises()
        expect(ring.attributes('aria-pressed')).toBe('true')
        expect(document.querySelector('[role="dialog"] [aria-label="Pinned"]')).not.toBeNull()
        card.unmount()
    })
    it('does not request details while tabbing to the navigation link, but opens from the ring', async () => {
        vi.stubGlobal('matchMedia', vi.fn((query: string) => ({matches: query === '(pointer: fine)'})))
        const send = vi.fn()
        let handlers!: SocketHandlers
        const dashboard = new Dashboard(h => { handlers = h; return {start() {}, stop() {}, send} })
        dashboard.start()
        handlers.onConnectionChange?.(true)
        const card = mount(ContainerCard, {props: {row}, attachTo: document.body, global: {
            plugins: [createAppRouter(createMemoryHistory())], provide: {[DASHBOARD as symbol]: dashboard},
        }})
        ;(card.get('a').element as HTMLAnchorElement).focus()
        await flushPromises()
        expect(send).not.toHaveBeenCalled()
        expect(document.querySelector('[role="dialog"]')).toBeNull()
        ;(card.get('button[aria-label="Show details for alpha"]').element as HTMLButtonElement).focus()
        await flushPromises()
        expect(send).toHaveBeenCalledWith(expect.objectContaining({type: 'container_details', name: 'alpha'}))
        expect(document.querySelector('[role="dialog"]')).not.toBeNull()
        card.unmount()
        dashboard.stop()
    })
    it("opens only a modal sheet on coarse pointer activation and restores focus without reopening", async () => {
        vi.stubGlobal('matchMedia', vi.fn((query: string) => ({matches: query === '(pointer: coarse)'})))
        const router = createRouter({history: createMemoryHistory(), routes: [{path: '/', component: {template: '<div />'}}, {path: '/containers/:name', name: 'container', component: {template: '<div />'}}]})
        const card = mount(ContainerCard, {props: {row}, attachTo: document.body, global: {plugins: [router]}})
        const ring = card.get('button[aria-label="Show details for alpha"]')
        await ring.trigger('pointerdown', {pointerType: 'touch'})
        ;(ring.element as HTMLButtonElement).focus()
        await card.vm.$nextTick()
        expect(document.querySelector('[role="dialog"]')).toBeNull()
        await ring.trigger('click')
        await flushPromises()
        expect(document.querySelector('[role="dialog"]')?.getAttribute('aria-modal')).toBe('true')
        expect(document.querySelector('[role="dialog"]')?.getAttribute('data-placement')).toBe('sheet')
        document.dispatchEvent(new KeyboardEvent('keydown', {key: 'Escape', bubbles: true}))
        await flushPromises()
        expect(document.querySelector('[role="dialog"]')).toBeNull()
        expect(document.activeElement).toBe(ring.element)
        await card.get('a').trigger('click')
        await flushPromises()
        expect(router.currentRoute.value.name).toBe('container')
        card.unmount()
    })
    it("returns a maximized touch sheet to the modal sheet on restore", async () => {
        vi.stubGlobal('matchMedia', vi.fn((query: string) => ({matches: query === '(pointer: coarse)'})))
        const router = createAppRouter(createMemoryHistory())
        await router.push('/')
        await router.isReady()
        const card = mount(ContainerCard, {props: {row}, attachTo: document.body, global: {plugins: [router]}})
        const ring = card.get('button[aria-label="Show details for alpha"]')
        await ring.trigger('pointerdown', {pointerType: 'touch'})
        await ring.trigger('click')
        await flushPromises()
        expect(document.querySelector('[role="dialog"]')?.getAttribute('data-placement')).toBe('sheet')
        ;[...document.querySelectorAll<HTMLButtonElement>('[role="dialog"] button')].find(button => button.textContent?.trim() === 'Maximize container details')!.click()
        await flushPromises()
        expect(router.currentRoute.value.query.details).toBe('alpha')
        ;(document.querySelector('[aria-label="Restore container details"]') as HTMLButtonElement).click()
        await vi.waitFor(() => expect(router.currentRoute.value.query.details).toBeUndefined())
        await flushPromises()
        const dialog = document.querySelector('[role="dialog"]')
        expect(dialog?.getAttribute('aria-modal')).toBe('true')
        expect(dialog?.getAttribute('data-placement')).toBe('sheet')
        card.unmount()
    })
    it('pins a nonmodal popover for touch activation on a fine-pointer laptop', async () => {
        vi.stubGlobal('matchMedia', vi.fn((query: string) => ({matches: query === '(pointer: fine)'})))
        const card = mount(ContainerCard, {props: {row}, attachTo: document.body, global: {plugins: [createAppRouter(createMemoryHistory())]}})
        const ring = card.get('button[aria-label="Show details for alpha"]')
        await ring.trigger('pointerdown', {pointerType: 'touch'})
        ;(ring.element as HTMLButtonElement).focus()
        await flushPromises()
        expect(document.querySelector('[role="dialog"]')).toBeNull()
        await ring.trigger('click')
        await card.trigger('pointerleave')
        await flushPromises()
        expect(document.querySelector('[role="dialog"]')?.getAttribute('aria-modal')).toBe('false')
        ;(document.querySelector('[aria-label="Close container details"]') as HTMLButtonElement).click()
        await flushPromises()
        expect(document.querySelector('[role="dialog"]')).toBeNull()
        expect(document.activeElement).toBe(ring.element)
        card.unmount()
    })
    it("delays hover, requests only while open, pins and dismisses without stale resurrection", async () => {
        vi.useFakeTimers()
        vi.stubGlobal('matchMedia', vi.fn((query: string) => ({matches: query === '(pointer: fine)'})))
        let handlers!: SocketHandlers
        const send = vi.fn<(message: ClientMessage) => void>()
        const detailsRequests = () => send.mock.calls.map(([message]) => message).filter(message => message.type === 'container_details')
        const menuRequests = () => send.mock.calls.map(([message]) => message).filter(message => message.type === 'get_action_menus')
        const dashboard = new Dashboard(h => { handlers = h; return {start() {}, stop() {}, send} })
        dashboard.start()
        handlers.onConnectionChange?.(true)
        const card = mount(ContainerCard, {props: {row}, attachTo: document.body, global: {
            plugins: [createAppRouter(createMemoryHistory())], provide: {[DASHBOARD as symbol]: dashboard},
        }})
        const ring = card.get('button[aria-label="Show details for alpha"]')
        expect(ring.element.closest('a')).toBeNull()
        await card.trigger('pointerenter', {pointerType: 'mouse'})
        await card.trigger('pointermove', {pointerType: 'mouse'})
        await vi.advanceTimersByTimeAsync(400)
        expect(document.querySelector('[role="dialog"]')).toBeNull()
        expect(send).not.toHaveBeenCalled()
        await vi.advanceTimersByTimeAsync(399)
        expect(document.querySelector('[role="dialog"]')).toBeNull()
        await vi.advanceTimersByTimeAsync(1)
        expect(document.querySelector('[role="dialog"]')).not.toBeNull()
        expect(detailsRequests()).toHaveLength(1)
        const request = detailsRequests()[0]!
        handlers.onMessage({type: 'container_details', v: PROTOCOL_VERSION, request_id: request.request_id,
            details: {name: 'alpha', card: {...row.card!, sessions: [{agent: 'one', state: 'waiting', activity_age_seconds: 300, latest_task: 'Review migrations'}]}, history: [], uptime_seconds: 90, base_image: 'Ubuntu', mode: 'clone'}})
        await vi.advanceTimersByTimeAsync(0)
        expect(document.body.textContent).toContain('Review migrations')
        expect(document.body.textContent).toContain('Ubuntu')
        handlers.onMessage({type: 'front_page', v: PROTOCOL_VERSION, view: {seq: 2, gathered_at: '', columns: [], repos: []}})
        await vi.advanceTimersByTimeAsync(0)
        expect(detailsRequests()).toHaveLength(2)
        expect(menuRequests()).toHaveLength(1)
        await ring.trigger('click')
        await card.trigger('pointerleave')
        await vi.advanceTimersByTimeAsync(500)
        expect(document.querySelector('[role="dialog"]')).not.toBeNull()
        document.dispatchEvent(new KeyboardEvent('keydown', {key: 'Escape', bubbles: true}))
        await vi.advanceTimersByTimeAsync(0)
        expect(document.querySelector('[role="dialog"]')).toBeNull()
        handlers.onMessage({type: 'front_page', v: PROTOCOL_VERSION, view: {seq: 3, gathered_at: '', columns: [], repos: []}})
        await vi.advanceTimersByTimeAsync(0)
        expect(detailsRequests()).toHaveLength(2)
        expect(menuRequests()).toHaveLength(2)
        handlers.onMessage({type: 'container_details', v: PROTOCOL_VERSION, request_id: request.request_id, details: {name: 'alpha', card: row.card!, history: [], uptime_seconds: null, base_image: null, mode: 'clone'}})
        await vi.advanceTimersByTimeAsync(0)
        expect(document.querySelector('[role="dialog"]')).toBeNull()
        await ring.trigger('focus')
        await vi.advanceTimersByTimeAsync(0)
        expect(document.querySelector('[role="dialog"]')).not.toBeNull()
        document.body.dispatchEvent(new Event('pointerdown', {bubbles: true}))
        await vi.advanceTimersByTimeAsync(0)
        expect(document.querySelector('[role="dialog"]')).toBeNull()
        card.unmount()
    })
    it.each([false, true])('applies Popup selections live to %s coarse details without trimming the payload', async coarse => {
        vi.stubGlobal('matchMedia', vi.fn((query: string) => ({matches: query === (coarse ? '(pointer: coarse)' : '(pointer: fine)')})))
        let handlers!: SocketHandlers
        const send = vi.fn<(message: ClientMessage) => void>()
        const detailsRequests = () => send.mock.calls.map(([message]) => message).filter(message => message.type === 'container_details')
        const menuRequests = () => send.mock.calls.map(([message]) => message).filter(message => message.type === 'get_action_menus')
        const dashboard = new Dashboard(h => { handlers = h; return {start() {}, stop() {}, send} })
        dashboard.start()
        handlers.onConnectionChange?.(true)
        const card = mount(ContainerCard, {props: {row}, attachTo: document.body, global: {
            plugins: [createAppRouter(createMemoryHistory())], provide: {[DASHBOARD as symbol]: dashboard},
        }})
        await card.get('button[aria-label="Show details for alpha"]').trigger('click')
        expect(detailsRequests()).toHaveLength(1)
        const request = detailsRequests()[0]!
        handlers.onMessage({type: 'container_details', v: PROTOCOL_VERSION, request_id: request.request_id,
            details: {name: 'alpha', card: {...row.card!, network: 'strict', pr: {number: 42, state: 'draft'}, inbox_unread: 2, warnings: [{kind: 'conflict', label: 'Conflict'}]}, history: [], uptime_seconds: 90, base_image: 'Ubuntu', mode: 'clone'}})
        await flushPromises()
        const panel = () => document.querySelector('[role="dialog"]')!
        expect(panel().textContent).toContain('Ubuntu')
        expect(panel().textContent).toContain('Agent sessions')
        const fields = ['agent', 'cpu', 'memory', 'git', 'pr', 'inbox', 'warnings', 'network', 'metadata'].map(name => ({name, label: name === 'cpu' ? 'CPU' : name, card_default: true}))
        handlers.onMessage({type: 'card_settings', v: PROTOCOL_VERSION, fields, card: null, popup: null})
        const settings = mount(SettingsPanel, {global: {provide: {[DASHBOARD as symbol]: dashboard}}})
        await settings.get('[aria-label="CPU in Popup"]').trigger('click')
        const saved = send.mock.calls.map(([message]) => message).filter(message => message.type === 'set_card_settings')[0]!
        expect(saved.card).toBeNull()
        expect(saved.popup).not.toContain('cpu')
        handlers.onMessage({type: 'card_settings', v: PROTOCOL_VERSION, fields, card: saved.card, popup: saved.popup, request_id: saved.request_id})
        await flushPromises()
        expect(panel().textContent).not.toContain('CPU')
        expect(panel().textContent).toContain('MEM')
        settings.unmount()
        send.mockClear()
        handlers.onMessage({type: 'card_settings', v: PROTOCOL_VERSION, fields: [], card: null, popup: []})
        await flushPromises()
        expect(panel().textContent).not.toContain('Agent sessions')
        expect(panel().textContent).not.toContain('CPU')
        expect(panel().textContent).not.toContain('MEM')
        expect(panel().textContent).not.toContain('Git:')
        expect(panel().textContent).not.toContain('PR #42')
        expect(panel().textContent).not.toContain('Inbox:')
        expect(panel().textContent).not.toContain('Conflict')
        expect(panel().textContent).not.toContain('Network:')
        expect(panel().textContent).not.toContain('Ubuntu')
        expect(panel().querySelector('a')?.textContent).toBe('Open container')
        handlers.onMessage({type: 'card_settings', v: PROTOCOL_VERSION, fields: [], card: null, popup: ['metadata']})
        await flushPromises()
        expect(panel().textContent).toContain('Ubuntu')
        expect(panel().textContent).not.toContain('Network:')
        handlers.onMessage({type: 'card_settings', v: PROTOCOL_VERSION, fields: [], card: null, popup: null})
        await flushPromises()
        expect(panel().textContent).toContain('Agent sessions')
        expect(panel().textContent).toContain('CPU')
        expect(panel().textContent).toContain('MEM')
        expect(panel().textContent).toContain('Git:')
        expect(panel().textContent).toContain('PR #42')
        expect(panel().textContent).toContain('Inbox: 2')
        expect(panel().textContent).toContain('Conflict')
        expect(panel().textContent).toContain('Network: strict')
        expect(send).not.toHaveBeenCalled()
        // A refresh request supersedes the first; closing cancels it too.
        handlers.onMessage({type: 'front_page', v: PROTOCOL_VERSION, view: {seq: 2, gathered_at: '', columns: [], repos: []}})
        await flushPromises()
        expect(detailsRequests()).toHaveLength(1)
        expect(menuRequests()).toHaveLength(1)
        const cancelled = detailsRequests()[0]!
        ;(panel().querySelector('button[aria-label="Close container details"]') as HTMLButtonElement).click()
        await flushPromises()
        expect(document.querySelector('[role="dialog"]')).toBeNull()
        handlers.onMessage({type: 'front_page', v: PROTOCOL_VERSION, view: {seq: 3, gathered_at: '', columns: [], repos: []}})
        await flushPromises()
        expect(detailsRequests()).toHaveLength(1)
        expect(menuRequests()).toHaveLength(2)
        await card.get('button[aria-label="Show details for alpha"]').trigger('click')
        await flushPromises()
        expect(detailsRequests()).toHaveLength(2)
        handlers.onMessage({type: 'container_details', v: PROTOCOL_VERSION, request_id: cancelled.request_id,
            details: {name: 'alpha', card: row.card!, history: [], uptime_seconds: 1, base_image: 'Stale image', mode: 'clone'}})
        await flushPromises()
        expect(panel().textContent).not.toContain('Stale image')
        expect(panel().textContent).toContain('Loading details')
        card.unmount()
        dashboard.stop()
    })
    it('reports a disconnected query instead of waiting forever', async () => {
        const dashboard = new Dashboard(() => ({start() {}, stop() {}, send() {}}))
        const card = mount(ContainerCard, {props: {row}, attachTo: document.body, global: {
            plugins: [createAppRouter(createMemoryHistory())], provide: {[DASHBOARD as symbol]: dashboard},
        }})
        await card.get('button[aria-label="Show details for alpha"]').trigger('focus')
        expect(document.body.textContent).toContain('Details unavailable while disconnected')
        card.unmount()
    })
})

describe("ContainerCard", () => {
    it.each([undefined, []])('shows current values without sparkline controls for missing history', history => {
        const card = render({...row, card: {...row.card!, cpu: {...row.card!.cpu, percent: 42}, history}})
        expect(card.get('[aria-label="CPU 42%: normal load"]').text()).toContain('42%')
        expect(card.find('[aria-label^="CPU history"]').exists()).toBe(false)
        card.unmount()
    })
    it.each([["waiting", "waiting for you"], ["busy", "working"], ["idle", "idle"], ["shell", "shell"], ["error:quota", "API error: quota"], ["mystery", "mystery"]])("words %s in its pill's label and keeps the ring's icon", (agent, label) => {
        const card = render({...row, agent, card: {...row.card!, sessions: [{agent: 'one', state: agent, activity_age_seconds: 1}]}})
        expect(card.get(".session-pill").attributes("aria-label")).toBe(`one: ${label}, 1s`)
        expect(card.find(".ring svg").exists()).toBe(true)
    })
    it("describes the container link with its phase and session pills", () => {
        const card = render({...row, state: "Stopped"})
        const description = card.get('a').attributes('aria-describedby')
        expect(description).toBeTruthy()
        const target = card.get(`[id="${description}"]`)
        expect(target.get('[data-status="stopped"]').text()).toBe("stopped")
        expect(target.findAll(".session-pill").map(p => p.attributes("aria-label"))).toEqual(["one: waiting for you, 5m", "two: working, 10s"])
    })
    it("provides words for load states independently of their colour", () => {
        const card = render({...row, card: {...row.card!, cpu: {...row.card!.cpu, percent: 380, load_level: "hi"}, memory: {...row.card!.memory, used_bytes: 1024, load_level: "mid"}}})
        expect(card.get('[aria-label="CPU 380%: high load"]').text()).toContain('high load')
        expect(card.get('[aria-label="Memory 1 KiB: moderate load"]').text()).toContain('moderate load')
    })
    it("shows labelled optional facts and hides absent ones", () => {
        const empty = render(row)
        expect(empty.find('[aria-label^="Pull request"]').exists()).toBe(false)
        expect(empty.find('[aria-label$="unread inbox messages"]').exists()).toBe(false)
        const full = render({...row, card: {...row.card!, pr: {number: 42, state: "draft"}, inbox_unread: 3, warnings: [{kind: "conflict", label: "Conflict"}], network: "loose"}})
        expect(full.get('[aria-label="Pull request 42: draft"]').text()).toContain("42")
        expect(full.find('[aria-label="3 unread inbox messages"]').exists()).toBe(true)
        expect(full.find('[aria-label="Conflict"]').exists()).toBe(true)
        expect(full.find('[aria-label="Network: loose"]').exists()).toBe(true)
    })
    it('uses resource-specific bundled symbols for CPU and memory', () => {
        const card = render(row)
        expect(card.get('[aria-label^="CPU "]').findComponent({name: 'Icon'}).props('name')).toBe('cpu')
        expect(card.get('[aria-label^="Memory "]').findComponent({name: 'Icon'}).props('name')).toBe('memory')
    })
    it("reports unavailable metrics and git counts without inventing zeroes", () => {
        const card = render(row)
        expect(card.get('[aria-label="CPU unknown: load unavailable"]').text()).toContain("?")
        expect(card.get('[aria-label="Memory ?: load unavailable"]').text()).toContain("?")
        expect(card.get('[aria-label="Git: ahead unavailable, behind unavailable"]').text()).toContain("↑? ↓?")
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
        expect(sync.attributes("title")).toBe(ref)
        expect(sync.attributes("aria-label")).toBe(`Git ${ref}: ahead 3, behind 1, diff +120 -4`)
        expect(sync.findComponent({name: 'Icon'}).props('name')).toBe(icon)
        expect(sync.get('.git-ahead').text()).toBe("↑3")
        expect(sync.get('.git-behind').text()).toBe("↓1")
        expect(sync.get('.git-diff').text()).toBe("+120 -4")
        expect(sync.attributes("data-fallback")).toBeUndefined()
        card.unmount()
    })
    it("shows a clean diff as a check, like the terminal dashboard", () => {
        const card = git({target: "host", diff: "clean", ref_label: "vs host branch dev"})
        expect(card.get('[data-sync] .git-diff').text()).toBe("✓")
        card.unmount()
    })
    it("marks a host branch standing in for the preferred target as a fallback", () => {
        const ref = "vs host branch main (orchestrator orch not running or not seen yet)"
        const card = git({target: "orchestrator", fallback: true, diff: "+1 -1", ref_label: ref})
        const sync = card.get('[data-sync]')
        expect(sync.attributes("data-fallback")).toBe("true")
        expect(sync.findComponent({name: 'Icon'}).props('name')).toBe("hub")
        expect(sync.get('.sync-fallback').text()).toBe("?")
        expect(sync.attributes("title")).toBe(ref)
        card.unmount()
    })
})


it("applies shared card field selection without removing navigation", async () => {
    let handlers!: SocketHandlers
    const dashboard = new Dashboard(h => { handlers = h; return {start() {}, stop() {}, send() {}} })
    dashboard.start()
    const card = mount(ContainerCard, {props: {row}, global: {
        plugins: [createAppRouter(createMemoryHistory())], provide: {[DASHBOARD as symbol]: dashboard},
    }})
    handlers.onMessage({type: "card_settings", v: PROTOCOL_VERSION, fields: [{name: "cpu", label: "CPU", card_default: true}], card: [], popup: null})
    await card.vm.$nextTick()
    expect(card.find('[aria-label^="CPU "]').exists()).toBe(false)
    expect(card.find('a').exists()).toBe(true)
    expect(card.find('button[aria-label="Show details for alpha"]').exists()).toBe(true)
})


it("hides failed-job warnings on Card while retaining status, details and navigation", async () => {
    let handlers!: SocketHandlers
    const send = vi.fn()
    const dashboard = new Dashboard(h => { handlers = h; return {start() {}, stop() {}, send} })
    dashboard.start()
    handlers.onConnectionChange?.(true)
    const fields = [{name: "warnings", label: "Warnings", card_default: true}]
    handlers.onMessage({type: "card_settings", v: PROTOCOL_VERSION, fields, card: null, popup: null})
    const router = createRouter({history: createMemoryHistory(), routes: [{path: '/', component: {template: '<div />'}}, {path: '/containers/:name', name: 'container', component: {template: '<div />'}}]})
    const card = mount(ContainerCard, {props: {row: {...row, agent: "idle", phase: "failed", card: {
        ...row.card!, sessions: [{agent: 'one', state: 'idle', activity_age_seconds: 1}], warnings: [{kind: "failed_job", label: "Failed job"}],
    }}}, global: {plugins: [router], provide: {[DASHBOARD as symbol]: dashboard}}})
    const panel = mount(SettingsPanel, {global: {provide: {[DASHBOARD as symbol]: dashboard}}})
    expect(card.text()).toContain("Failed job")
    expect(card.find('[data-status="failed"]').exists()).toBe(true)
    await panel.get('[aria-label="Warnings on Card"]').trigger('click')
    const saved = send.mock.calls[0][0]
    expect(saved.card).toEqual([])
    handlers.onMessage({type: "card_settings", v: PROTOCOL_VERSION, fields, card: saved.card, popup: null, request_id: saved.request_id})
    await flushPromises()
    expect(card.text()).not.toContain("Failed job")
    expect(card.find('[data-status="failed"]').exists()).toBe(false)
    expect(card.get('.ring').attributes('data-ring-status')).toBe('idle')
    await card.setProps({row: {...row, agent: "waiting", phase: "failed"}})
    expect(card.get('.ring').attributes('data-ring-status')).toBe('waiting')
    expect(card.find('[data-status="failed"]').exists()).toBe(false)
    const ring = card.get('button[aria-label="Show details for alpha"]')
    await ring.trigger('click')
    await flushPromises()
    expect(ring.attributes('aria-expanded')).toBe('true')
    expect(send).toHaveBeenLastCalledWith(expect.objectContaining({type: 'container_details', name: 'alpha'}))
    await card.get('a').trigger('click')
    await flushPromises()
    expect(router.currentRoute.value.name).toBe('container')
    card.unmount()
    panel.unmount()
    dashboard.stop()
})

it('renders several server defaults and explicit selections independently of Popup fields', async () => {
    let handlers!: SocketHandlers
    const dashboard = new Dashboard(h => { handlers = h; return {start() {}, stop() {}, send() {}} })
    dashboard.start()
    const fields = [
        {name: 'agent', label: 'Agent', card_default: true},
        {name: 'cpu', label: 'CPU', card_default: true},
        {name: 'memory', label: 'Memory', card_default: false},
        {name: 'git', label: 'Git', card_default: true},
    ]
    const card = mount(ContainerCard, {props: {row}, global: {
        plugins: [createAppRouter(createMemoryHistory())], provide: {[DASHBOARD as symbol]: dashboard},
    }})
    handlers.onMessage({type: 'card_settings', v: PROTOCOL_VERSION, fields, card: null, popup: ['memory']})
    await flushPromises()
    expect(card.findAll('.session-pill')).toHaveLength(2)
    expect(card.find('[aria-label^="CPU "]').exists()).toBe(true)
    expect(card.find('[aria-label^="Memory "]').exists()).toBe(false)
    expect(card.find('[aria-label^="Git: "]').exists()).toBe(true)
    handlers.onMessage({type: 'card_settings', v: PROTOCOL_VERSION, fields, card: ['memory', 'git'], popup: ['cpu']})
    await flushPromises()
    expect(card.findAll('.session-pill')).toHaveLength(0)
    expect(card.find('[aria-label^="CPU "]').exists()).toBe(false)
    expect(card.find('[aria-label^="Memory "]').exists()).toBe(true)
    expect(card.find('[aria-label^="Git: "]').exists()).toBe(true)
    handlers.onMessage({type: 'card_settings', v: PROTOCOL_VERSION, fields, card: null, popup: []})
    await flushPromises()
    expect(card.find('[aria-label^="CPU "]').exists()).toBe(true)
    expect(card.find('[aria-label^="Memory "]').exists()).toBe(false)
    card.unmount()
    dashboard.stop()
})

it("settings display independent surface defaults", async () => {
    let handlers!: SocketHandlers
    const dashboard = new Dashboard(h => { handlers = h; return {start() {}, stop() {}, send() {}} })
    dashboard.start()
    handlers.onConnectionChange?.(true)
    handlers.onMessage({type: "card_settings", v: PROTOCOL_VERSION, fields: [
        {name: "cpu", label: "CPU", card_default: true, popup_default: false},
        {name: "memory", label: "Memory", card_default: false, popup_default: true},
    ], card: null, popup: null})
    const panel = mount(SettingsPanel, {global: {provide: {[DASHBOARD as symbol]: dashboard}}})
    expect(panel.get('[aria-label="CPU on Card"]').attributes('aria-checked')).toBe('true')
    expect(panel.get('[aria-label="CPU in Popup"]').attributes('aria-checked')).toBe('false')
    expect(panel.get('[aria-label="Memory on Card"]').attributes('aria-checked')).toBe('false')
    expect(panel.get('[aria-label="Memory in Popup"]').attributes('aria-checked')).toBe('true')
    panel.unmount()
    dashboard.stop()
})

it("settings toggle sends independent lists and reset restores defaults", async () => {
    let handlers!: SocketHandlers
    const send = vi.fn()
    const dashboard = new Dashboard(h => { handlers = h; return {start() {}, stop() {}, send} })
    dashboard.start()
    handlers.onConnectionChange?.(true)
    handlers.onMessage({type: "card_settings", v: PROTOCOL_VERSION, fields: [{name: "cpu", label: "CPU", card_default: true}], card: null, popup: null})
    const panel = mount(SettingsPanel, {global: {provide: {[DASHBOARD as symbol]: dashboard}}})
    await panel.get('[aria-label="CPU on Card"]').trigger('click')
    expect(send).toHaveBeenCalledWith(expect.objectContaining({type: 'set_card_settings', v: PROTOCOL_VERSION, card: [], popup: null}))
    handlers.onMessage({type: "card_settings", v: PROTOCOL_VERSION, fields: [{name: "cpu", label: "CPU", card_default: true}], card: [], popup: null, request_id: send.mock.calls[0][0].request_id})
    await panel.vm.$nextTick()
    await panel.get('button[data-reset-card-settings]').trigger('click')
    expect(send).toHaveBeenLastCalledWith(expect.objectContaining({type: 'set_card_settings', v: PROTOCOL_VERSION, card: null, popup: null}))
    dashboard.stop()
})

describe("Fixed card slots", () => {
    const ORDER = ["context", "tokens", "resources", "sync", "attention"]
    const full: ContainerRow = {...row, orchestrator: true, card: {...row.card!,
        context: {context_tokens: 82000, context_window: 200000, context_level: "ok"}, fresh_tokens: 812000,
        cpu: {percent: 12, limit_cores: null, load_level: "ok"}, memory: {used_bytes: 1048576, limit_bytes: null, load_level: "ok"},
        git: {ahead: 4, behind: 0, target: "pr", diff: "+12 -3", ref_label: "vs PR #42 head", host_ahead: 9, host_behind: 2, host_ref_label: "vs host branch dev"},
        pr: {number: 42, state: "open"}, inbox_unread: 2, warnings: [], network: "loose"}}
    const bare: ContainerRow = {...row, name: "beta", cells: ["beta"], agent: null, state: "Stopped", card: {...row.card!, sessions: [],
        git: {ahead: null, behind: null}, pr: null, inbox_unread: null, warnings: [], network: null}}
    const slots = (card: ReturnType<typeof render>) => card.findAll("[data-slot]").map(slot => slot.attributes("data-slot"))
    const widths = (card: ReturnType<typeof render>) => {
        const style = card.get(".slots").attributes("style") ?? ""
        const columns = /--slot-columns:\s*([^;]+)/.exec(style)?.[1].trim().split(/\s+/) ?? []
        return Object.fromEntries(slots(card).map((name, index) => [name, columns[index]]))
    }
    async function withSettings(card: string[] | null, sync?: "target" | "host") {
        let handlers!: SocketHandlers
        const dashboard = new Dashboard(h => { handlers = h; return {start() {}, stop() {}, send() {}} })
        dashboard.start()
        const fields = ["agent", "tokens", "context", "cpu", "memory", "git", "pr", "inbox", "warnings", "network"]
            .map(name => ({name, label: name, card_default: true}))
        handlers.onMessage({type: "card_settings", v: PROTOCOL_VERSION, fields, card, popup: null, ...(sync ? {sync} : {})})
        const mountRow = (value: ContainerRow) => mount(ContainerCard, {props: {row: value}, global: {
            plugins: [createAppRouter(createMemoryHistory())], provide: {[DASHBOARD as symbol]: dashboard}}})
        await flushPromises()
        return {a: mountRow(full), b: mountRow(bare)}
    }

    it("keeps each field in the same slot on cards with different data", () => {
        const a = render(full), b = render(bare)
        expect(slots(a)).toEqual(ORDER)
        expect(slots(b)).toEqual(ORDER)
        expect(a.findAll('[data-slot] .session-pill')).toHaveLength(0)
        expect(a.get('[data-slot="context"]').find('[aria-label^="Context"]').exists()).toBe(true)
        expect(a.get('[data-slot="tokens"]').text()).toBe("812k tok")
        expect(a.get('[data-slot="resources"]').find('[aria-label^="CPU 12%"]').exists()).toBe(true)
        expect(a.get('[data-slot="resources"]').find('[aria-label^="Memory 1 MiB"]').exists()).toBe(true)
        expect(a.get('[data-slot="sync"]').find("[data-sync]").exists()).toBe(true)
        expect(a.get('[data-slot="attention"]').find('[aria-label="2 unread inbox messages"]').exists()).toBe(true)
        expect(a.get('[data-slot="attention"]').find('[aria-label="Network: loose"]').exists()).toBe(true)
        for (const name of ["context", "tokens", "attention"]) {
            expect(b.get(`[data-slot="${name}"]`).text()).toBe("—")
            expect(b.get(`[data-slot="${name}"] .slot-empty`).attributes("aria-hidden")).toBe("true")
        }
        expect(widths(a)).toEqual(widths(b))
        expect(Object.values(widths(a)).every(Boolean)).toBe(true)
    })

    it("hides a slot without moving or resizing the others' columns", async () => {
        const shown = await withSettings(null)
        const hidden = await withSettings(["agent", "context", "cpu", "memory", "git", "pr", "inbox", "warnings", "network"])
        expect(slots(hidden.a)).toEqual(ORDER.filter(name => name !== "tokens"))
        expect(slots(hidden.b)).toEqual(slots(hidden.a))
        expect(widths(hidden.a)).toEqual(widths(hidden.b))
        const {tokens: _, ...rest} = widths(shown.a)
        expect(widths(hidden.a)).toEqual(rest)
    })

    it("shows a slot while any of its fields is selected, and only those fields", async () => {
        const {a} = await withSettings(["memory", "network"])
        expect(slots(a)).toEqual(["resources", "attention"])
        expect(a.get('[data-slot="resources"]').find('[aria-label^="CPU "]').exists()).toBe(false)
        expect(a.get('[data-slot="resources"]').find('[aria-label^="Memory "]').exists()).toBe(true)
        expect(a.get('[data-slot="attention"]').find('[aria-label$="unread inbox messages"]').exists()).toBe(false)
    })

    it("switches the sync slot between the sync target and the host branch", async () => {
        const target = (await withSettings(null, "target")).a.get('[data-slot="sync"] [data-sync]')
        expect(target.attributes("data-sync")).toBe("pr")
        expect(target.get(".git-ahead").text()).toBe("↑4")
        expect(target.get(".git-diff").text()).toBe("+12 -3")
        const host = (await withSettings(null, "host")).a.get('[data-slot="sync"] [data-sync]')
        expect(host.attributes("data-sync")).toBe("host")
        expect(host.findComponent({name: "Icon"}).props("name")).toBe("call-split")
        expect(host.get(".git-ahead").text()).toBe("↑9")
        expect(host.get(".git-behind").text()).toBe("↓2")
        expect(host.find(".git-diff").exists()).toBe(false)
        expect(host.attributes("aria-label")).toBe("Git vs host branch dev: ahead 9, behind 2")
        expect(host.attributes("title")).toBe("vs host branch dev")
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

    it("always shows the pull request as a state-coloured GitHub link, whatever the card settings", async () => {
        const withPr = (state: "open" | "draft" | "merged" | "closed" | null, slug: string | null | undefined = "acme/widgets"): ContainerRow =>
            ({...full, card: {...full.card!, pr: {number: 42, state, slug}}})
        for (const state of ["open", "draft", "merged", "closed"] as const) {
            const link = render(withPr(state)).get("a.pr")
            expect(link.attributes("href")).toBe("https://github.com/acme/widgets/pull/42")
            expect(link.attributes("data-pr-state")).toBe(state)
            expect(link.text()).toContain("#42")
        }
        // Slot settings never hide it: it is not a slot.
        let handlers!: SocketHandlers
        const dashboard = new Dashboard(h => { handlers = h; return {start() {}, stop() {}, send() {}} })
        dashboard.start()
        handlers.onMessage({type: "card_settings", v: PROTOCOL_VERSION, fields: [{name: "pr", label: "pr", card_default: true}], card: [], popup: null})
        const hidden = mount(ContainerCard, {props: {row: withPr("open")}, global: {plugins: [createAppRouter(createMemoryHistory())], provide: {[DASHBOARD as symbol]: dashboard}}})
        expect(hidden.get("a.pr").attributes("data-pr-state")).toBe("open")
        // Without a slug there is no URL: the number stays, unlinked.
        const unlinked = render(withPr("open", null))
        expect(unlinked.find("a.pr").exists()).toBe(false)
        expect(unlinked.get(".pr").text()).toContain("#42")
        expect(render(bare).find(".pr").exists()).toBe(false)
    })

    it("marks an orchestrator and an unlisted orchestrator's child with icons", () => {
        const orchestrator = render(full)
        expect(orchestrator.get('[data-role-icon]').attributes("aria-label")).toBe("Orchestrator")
        expect(orchestrator.get('[data-role-icon]').text()).toBe("⎈")
        const child = mount(ContainerCard, {props: {row: {...bare, child: {orchestrator: "alpha-orch", orchestrator_short_name: "orch", state: "working", runner: null}}, childMarker: true},
            global: {plugins: [createAppRouter(createMemoryHistory())]}})
        expect(child.get('[data-role-icon]').attributes("aria-label")).toBe("Child of orch")
        expect(child.get('[data-role-icon]').findComponent({name: "Icon"}).props("name")).toBe("child")
        expect(render(bare).find('[data-role-icon]').exists()).toBe(false)
    })
})

it("settings choose the sync variant and keep it when a field changes", async () => {
    let handlers!: SocketHandlers
    const send = vi.fn()
    const dashboard = new Dashboard(h => { handlers = h; return {start() {}, stop() {}, send} })
    dashboard.start()
    handlers.onConnectionChange?.(true)
    const fields = [{name: "git", label: "Git", card_default: true}]
    handlers.onMessage({type: "card_settings", v: PROTOCOL_VERSION, fields, card: null, popup: null, sync: "target"})
    const panel = mount(SettingsPanel, {global: {provide: {[DASHBOARD as symbol]: dashboard}}})
    const select = panel.get<HTMLSelectElement>('select[aria-label="Sync slot"]')
    expect(select.element.value).toBe("target")
    await select.setValue("host")
    expect(send).toHaveBeenLastCalledWith(expect.objectContaining({type: "set_card_settings", card: null, popup: null, sync: "host"}))
    handlers.onMessage({type: "card_settings", v: PROTOCOL_VERSION, fields, card: null, popup: null, sync: "host", request_id: send.mock.lastCall![0].request_id})
    await flushPromises()
    expect(panel.get<HTMLSelectElement>('select[aria-label="Sync slot"]').element.value).toBe("host")
    await panel.get('[aria-label="Git on Card"]').trigger("click")
    expect(send).toHaveBeenLastCalledWith(expect.objectContaining({card: [], sync: "host"}))
    handlers.onMessage({type: "card_settings", v: PROTOCOL_VERSION, fields, card: [], popup: null, sync: "host", request_id: send.mock.lastCall![0].request_id})
    await flushPromises()
    await panel.get("button[data-reset-card-settings]").trigger("click")
    expect(send).toHaveBeenLastCalledWith(expect.objectContaining({card: null, popup: null, sync: null}))
    panel.unmount()
    dashboard.stop()
})

describe("Session pills on the title row (protocol samples)", () => {
    const sample = (page: keyof typeof samples.front_pages, name: string) =>
        (samples.front_pages[page] as {repos: {containers: ContainerRow[]}[]}).repos[0]!.containers.find(c => c.name === name)!
    it("shows exactly one status pill for one busy session, with no duplicate status chip", () => {
        const card = render(sample("agent_sessions", "work-one"))
        const pills = card.findAll(".list-row-trailing .session-pill")
        expect(pills).toHaveLength(1)
        expect(pills[0]!.attributes("data-state")).toBe("busy")
        expect(pills[0]!.text()).toBe("●1m")
        expect(card.findAllComponents(StatusChip)).toHaveLength(0)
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
        expect(card.get(".list-row-trailing").text()).not.toMatch(/waiting|working|idle|shell|error/)
    })
    it("shows the phase of a stopped container but none for a running one", () => {
        const stopped = render(sample("stopped_and_running", "work-main"))
        expect(stopped.get('.list-row-trailing [data-status="stopped"]').text()).toBe("stopped")
        const running = render(sample("stopped_and_running", "work-next"))
        expect(running.findAllComponents(StatusChip)).toHaveLength(0)
    })
    it.each(["Frozen", "Stopped"])("shows the %s state, being not Running", state => {
        expect(render({...row, state}).find(`.list-row-trailing [data-status="${state.toLowerCase()}"]`).exists()).toBe(true)
    })
    it("shows a row phase such as booting even while Running", () => {
        expect(render({...row, phase: "booting"}).find('.list-row-trailing [data-status="booting"]').exists()).toBe(true)
    })
    it("keeps the title row on one line: name cut short with its full name as the tooltip", () => {
        const card = render(sample("agent_sessions", "work-many"))
        expect(card.classes()).toContain("one-line")
        expect(card.get(".name").attributes("title")).toBe(card.get(".name").text())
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
