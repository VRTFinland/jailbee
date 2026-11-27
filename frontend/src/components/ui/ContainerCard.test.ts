import {mount} from "@vue/test-utils"
import {describe, expect, it, vi, afterEach} from "vitest"
import {Dashboard, DASHBOARD} from "../../dashboard"
import type {SocketHandlers} from "../../socket"
import {createMemoryHistory} from "vue-router"
import {createAppRouter} from "../../router"
import type {ContainerRow} from "../../protocol"
import ContainerCard from "./ContainerCard.vue"
import SettingsPanel from "../SettingsPanel.vue"

const row: ContainerRow = {
    name: "alpha", indent: "", agent: "waiting", state: "Running", phase: null,
    cells: ["alpha"], depth: 0, orchestrator: false, child_count: 0, child: null,
    card: {sessions: [{agent: "one", state: "waiting", activity_age_seconds: 300},
        {agent: "two", state: "busy", activity_age_seconds: 10}],
    cpu: {percent: null, limit_cores: null, load_level: "ok"},
    memory: {used_bytes: null, limit_bytes: null, load_level: "ok"}, git: {ahead: null, behind: null}},
}
function render(value: ContainerRow) {
    return mount(ContainerCard, {props: {row: value}, global: {plugins: [createAppRouter(createMemoryHistory())]}})
}

afterEach(() => { vi.useRealTimers(); document.body.innerHTML = "" })

describe("ContainerCard details", () => {
    it("delays hover, requests only while open, pins and dismisses without stale resurrection", async () => {
        vi.useFakeTimers()
        Object.defineProperty(window, "matchMedia", {writable: true, value: vi.fn(() => ({matches: true}))})
        let handlers!: SocketHandlers
        const send = vi.fn()
        const dashboard = new Dashboard(h => { handlers = h; return {start() {}, stop() {}, send} })
        dashboard.start()
        handlers.onConnectionChange?.(true)
        const card = mount(ContainerCard, {props: {row}, attachTo: document.body, global: {
            plugins: [createAppRouter(createMemoryHistory())], provide: {[DASHBOARD as symbol]: dashboard},
        }})
        const ring = card.get('button[aria-label="Show details for alpha"]')
        expect(ring.element.closest('a')).toBeNull()
        await card.trigger('pointerenter', {pointerType: 'mouse'})
        await vi.advanceTimersByTimeAsync(399)
        expect(send).not.toHaveBeenCalled()
        await vi.advanceTimersByTimeAsync(1)
        expect(send).toHaveBeenCalledTimes(1)
        const request = send.mock.calls[0][0]
        handlers.onMessage({type: 'container_details', v: 10, request_id: request.request_id,
            details: {name: 'alpha', card: {...row.card!, sessions: [{agent: 'one', state: 'waiting', activity_age_seconds: 300, latest_task: 'Review migrations'}]}, history: [], uptime_seconds: 90, base_image: 'Ubuntu', mode: 'clone'}})
        await vi.advanceTimersByTimeAsync(0)
        expect(document.body.textContent).toContain('Review migrations')
        expect(document.body.textContent).toContain('Ubuntu')
        handlers.onMessage({type: 'front_page', v: 10, view: {seq: 2, gathered_at: '', columns: [], repos: []}})
        await vi.advanceTimersByTimeAsync(0)
        expect(send).toHaveBeenCalledTimes(2)
        await ring.trigger('click')
        await card.trigger('pointerleave')
        await vi.advanceTimersByTimeAsync(500)
        expect(document.querySelector('[role="dialog"]')).not.toBeNull()
        document.dispatchEvent(new KeyboardEvent('keydown', {key: 'Escape', bubbles: true}))
        await vi.advanceTimersByTimeAsync(0)
        expect(document.querySelector('[role="dialog"]')).toBeNull()
        handlers.onMessage({type: 'front_page', v: 10, view: {seq: 3, gathered_at: '', columns: [], repos: []}})
        await vi.advanceTimersByTimeAsync(0)
        expect(send).toHaveBeenCalledTimes(2)
        handlers.onMessage({type: 'container_details', v: 10, request_id: request.request_id, details: {name: 'alpha', card: row.card!, history: [], uptime_seconds: null, base_image: null, mode: 'clone'}})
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
    it.each([["waiting", "waiting for you"], ["busy", "working"], ["idle", "idle"], ["shell", "shell"], ["error:quota", "API error: quota"], ["mystery", "mystery"]])("words and illustrates %s", (agent, label) => {
        const card = render({...row, agent})
        expect(card.get(".state-word").text()).toBe(label)
        expect(card.find(".ring svg").exists()).toBe(true)
    })
    it.each(["Running", "Frozen", "Stopped"])("words container state %s without an agent", state => {
        expect(render({...row, agent: null, state}).get(".state-word").text()).toBe(state.toLowerCase())
    })
    it("labels sessions and uses the selected state's age, not a newer unrelated session", () => {
        const card = render(row)
        expect(card.get('[aria-label="Latest activity 5m ago"]').text()).toContain("5m")
        expect(card.get(".state-word").text()).toBe("waiting for you")
        expect(card.find('[data-status="waiting"]').exists()).toBe(false)
        expect(card.findAll("[data-session]").map(x => x.attributes("aria-label"))).toEqual(["one: waiting for you", "two: working"])
    })
    it("describes the container link with its state and activity", () => {
        const card = render(row)
        const description = card.get('a').attributes('aria-describedby')
        expect(description).toBeTruthy()
        expect(card.get(`[id="${description}"]`).text()).toBe('waiting for you · 5m')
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
    it("reports unavailable metrics and git counts without inventing zeroes", () => {
        const card = render(row)
        expect(card.get('[aria-label="CPU unknown: load unavailable"]').text()).toContain("?")
        expect(card.get('[aria-label="Memory ?: load unavailable"]').text()).toContain("?")
        expect(card.get('[aria-label="Git: ahead unavailable, behind unavailable"]').text()).toContain("↑? ↓?")
    })
})


it("applies shared card field selection without removing navigation", async () => {
    let handlers!: SocketHandlers
    const dashboard = new Dashboard(h => { handlers = h; return {start() {}, stop() {}, send() {}} })
    dashboard.start()
    const card = mount(ContainerCard, {props: {row}, global: {
        plugins: [createAppRouter(createMemoryHistory())], provide: {[DASHBOARD as symbol]: dashboard},
    }})
    handlers.onMessage({type: "card_settings", v: 10, fields: [{name: "cpu", label: "CPU", card_default: true}], card: [], popup: null})
    await card.vm.$nextTick()
    expect(card.find('[aria-label^="CPU "]').exists()).toBe(false)
    expect(card.find('a').exists()).toBe(true)
    expect(card.find('button[aria-label="Show details for alpha"]').exists()).toBe(true)
})


it("settings toggle sends independent lists and reset restores defaults", async () => {
    let handlers!: SocketHandlers
    const send = vi.fn()
    const dashboard = new Dashboard(h => { handlers = h; return {start() {}, stop() {}, send} })
    dashboard.start()
    handlers.onConnectionChange?.(true)
    handlers.onMessage({type: "card_settings", v: 10, fields: [{name: "cpu", label: "CPU", card_default: true}], card: null, popup: null})
    const panel = mount(SettingsPanel, {global: {provide: {[DASHBOARD as symbol]: dashboard}}})
    await panel.get('[aria-label="CPU on Card"]').trigger('click')
    expect(send).toHaveBeenCalledWith(expect.objectContaining({type: 'set_card_settings', v: 10, card: [], popup: null}))
    handlers.onMessage({type: "card_settings", v: 10, fields: [{name: "cpu", label: "CPU", card_default: true}], card: [], popup: null, request_id: send.mock.calls[0][0].request_id})
    await panel.vm.$nextTick()
    await panel.get('button[data-reset-card-settings]').trigger('click')
    expect(send).toHaveBeenLastCalledWith(expect.objectContaining({type: 'set_card_settings', v: 10, card: null, popup: null}))
    dashboard.stop()
})
