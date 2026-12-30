// Stable card height (#267): a card draws the same rows whatever data it has,
// so a card that gains a PR, an exception, card data or timeline samples never
// moves the cards below it.
import {flushPromises, mount} from "@vue/test-utils"
import {afterEach, describe, expect, it} from "vitest"
import {createMemoryHistory, createRouter} from "vue-router"
import {Dashboard, DASHBOARD} from "../../dashboard"
import type {ContainerCardData, ContainerRow} from "../../protocol"
import ContainerCard from "./ContainerCard.vue"

const bare: ContainerRow = {
    name: "alpha", short_name: "alpha", agent: null, state: "Running", phase: null,
    cells: ["alpha"], depth: 0, orchestrator: false, child_count: 0, child: null,
}
const card: ContainerCardData = {
    sessions: [], cpu: {percent: 12, limit_cores: 2, load_level: "ok"},
    memory: {used_bytes: 1024, limit_bytes: 4096, load_level: "ok"}, git: {ahead: 0, behind: 0},
}
const full: ContainerCardData = {
    ...card,
    pr: {number: 7, state: "open", slug: "o/r"},
    exceptions: {loose: true, loose_seconds_left: 600, egress: ["pypi.org"],
        mounts: [{kind: "docs", letter: "D", attached: true, configured: true, level: "hour", seconds_left: 100}]},
    history: [{at: "2026-12-15T10:00:00Z", cpu_percent: 1, memory_bytes: 1, agent_state: "busy"}, {at: "2026-12-15T10:01:00Z", cpu_percent: 1, memory_bytes: 1, agent_state: "waiting"}],
}

function router() {
    const stub = {template: "<div />"}
    return createRouter({history: createMemoryHistory(), routes: [
        {path: "/", name: "front", component: stub},
        {path: "/containers/:name", name: "container", component: stub},
    ]})
}
function dashboardWith(fields: string[]) {
    const dashboard = new Dashboard(() => ({start() {}, stop() {}, send: () => true}))
    dashboard.state.cardSettings = {type: "card_settings", v: 1, card: fields, popup: null, fields: fields.map(name => ({name, label: name, card_default: true, popup_default: true})), sync: "target"}
    return dashboard
}
const ALL = ["agent", "agent_timeline", "tokens", "context", "cpu", "memory", "git", "pr", "inbox", "warnings", "network"]

/** The card's rows: the body's direct children, and whether the timeline area is reserved. */
async function rows(value: ContainerRow, props: Record<string, unknown> = {}, fields = ALL) {
    const r = router()
    await r.push("/")
    const wrapper = mount(ContainerCard, {props: {row: value, ...props}, attachTo: document.body,
        global: {plugins: [r], provide: {[DASHBOARD as symbol]: dashboardWith(fields)}}})
    await flushPromises()
    const body = wrapper.get(".list-row-body").element
    const set = [...body.children].map(el => `${el.tagName.toLowerCase()}.${[...el.classList].filter(c => !c.startsWith("data-v")).sort().join(".")}`)
    const timeline = wrapper.get(".list-row").attributes("data-timeline") !== undefined
    const slots = wrapper.findAll(".metrics [data-slot]").map(slot => slot.attributes("data-slot"))
    wrapper.unmount()
    return {set, timeline, slots}
}

afterEach(() => { document.body.innerHTML = "" })

describe("Stable card height", () => {
    it.each([false, true])("draws the same rows with and without PR, exceptions, card data and timeline samples (compact %s)", async compact => {
        const none = await rows(bare, {compact})
        const plain = await rows({...bare, card}, {compact})
        const rich = await rows({...bare, card: full}, {compact, runner: "claude"})
        expect(none).toEqual(plain)
        expect(rich).toEqual(plain)
        expect(plain.set.some(row => row.includes(".runner"))).toBe(true)
        expect(plain.set.some(row => row.includes(".metrics"))).toBe(true)
        expect(plain.set.some(row => row.includes(".exceptions"))).toBe(false)
        expect(plain.slots).toEqual(["context", "tokens", "resources", "sync", "attention"])
    })

    it("reserves the timeline area on every full card while its field is enabled, and only then", async () => {
        expect((await rows(bare)).timeline).toBe(true)
        expect((await rows({...bare, card})).timeline).toBe(true)
        expect((await rows({...bare, card: full})).timeline).toBe(true)
        expect((await rows({...bare, card: full}, {}, ALL.filter(f => f !== "agent_timeline"))).timeline).toBe(false)
    })

    it("fills empty slots and an empty runner line with a dash when there is no card data", async () => {
        const r = router()
        await r.push("/")
        const wrapper = mount(ContainerCard, {props: {row: bare}, global: {plugins: [r], provide: {[DASHBOARD as symbol]: dashboardWith(ALL)}}})
        await flushPromises()
        expect(wrapper.get(".runner").text()).toBe("—")
        expect(wrapper.findAll(".metrics [data-slot]").map(slot => slot.text())).toEqual(["—", "—", "—", "—", "—"])
        wrapper.unmount()
    })
})

describe("Fixed layout", () => {
    it('keeps the name, creation text, context and signed Git readings available', async () => {
        const r = router()
        await r.push('/')
        const shortName = 'feature-very-long-container-name-tailend'
        const wrapper = mount(ContainerCard, {props: {fixed: true, row: {...bare, name: `work-${shortName}`, short_name: shortName, create_phase: 'cloning', card: {
            ...full, context: {context_tokens: 910000, context_window: 1000000, context_percent: 91,
                context_urgency: 'pressure', context_label: 'Pressure', context_reason: null},
            git: {ahead: 0, behind: 0, diff: '+124780 -8427'},
        }}}, global: {plugins: [r]}})
        const name = wrapper.get(`a[aria-label="${shortName}"]`)
        expect(name.attributes('href')).toBe(`/containers/work-${shortName}`)
        expect(name.text()).toContain(shortName)
        expect(wrapper.get('[role="status"]').text()).toBe('Creating · cloning')
        const usage = wrapper.get('[role="group"][aria-label="Usage"]')
        expect(usage.text()).toMatch(/910k.*91%.*Pressure/)
        const git = wrapper.get('[role="group"][aria-label="Git"]')
        expect(git.text()).toMatch(/\+125k.*−8\.4k/)
        expect(git.get('[title]').attributes('title')).toContain('+124780 -8427')
        await wrapper.setProps({row: {...bare, card: {...full, git: {ahead: 0, behind: 0, diff: 'clean'}}}})
        expect(git.text()).toMatch(/\+0.*−0/)
        wrapper.unmount()
    })

    it("keeps named columns and footer slots in place as readings arrive", async () => {
        const r = router()
        await r.push('/')
        const wrapper = mount(ContainerCard, {props: {row: bare, fixed: true},
            global: {plugins: [r], provide: {[DASHBOARD as symbol]: dashboardWith(ALL)}}})
        const region = (name: string) => wrapper.get(`[role="group"][aria-label="${name}"]`)
        const groups = ['Access', 'Git', 'Usage', 'Card indicators']
        const before = groups.map(name => region(name).element)
        expect(region('Usage').text()).toContain('?')
        expect(region('Card indicators').find('a').exists()).toBe(false)
        await wrapper.setProps({row: {...bare, card: {...full, cpu: {...full.cpu, percent: 0}}}})
        expect(groups.map(name => region(name).element)).toEqual(before)
        expect(region('Usage').text()).toContain('0%')
        expect(wrapper.find('[role="button"][aria-label^="Agent timeline:"]').exists()).toBe(true)
        await region('Usage').get('[role="link"][aria-label^="CPU 0%:"]').trigger('click')
        await flushPromises()
        expect(r.currentRoute.value.fullPath).toBe('/containers/alpha?section=activity')
        expect(wrapper.emitted('navigate')).toHaveLength(1)
        expect(region('Usage').text()).toContain('—')
        expect(region('Git').text()).toContain('↑0')
        expect(region('Card indicators').get('a').attributes('href')).toBe('https://github.com/o/r/pull/7')
        wrapper.unmount()
    })
})

describe("Exceptions in the attention slot", () => {
    async function render(data: ContainerCardData, fields = ALL) {
        const r = router()
        await r.push("/")
        const dashboard = dashboardWith(fields)
        const wrapper = mount(ContainerCard, {props: {row: {...bare, card: data}}, attachTo: document.body,
            global: {plugins: [r], provide: {[DASHBOARD as symbol]: dashboard}}})
        await flushPromises()
        return {wrapper, r}
    }
    it("shows an icon with the count of exceptions, named in its tooltip", async () => {
        const {wrapper} = await render(full)
        const trigger = wrapper.get('[data-slot="attention"] [data-exceptions]')
        expect(trigger.text()).toBe("3")
        expect(trigger.find("svg").exists()).toBe(true)
        expect(trigger.attributes("aria-label")).toBe("3 exceptions: network loose, 10 min left; mounts attached: docs; extra egress: pypi.org")
        await trigger.trigger("mouseenter")
        await flushPromises()
        expect(document.body.querySelector('[role="tooltip"]')?.textContent).toBe("Show exceptions")
        wrapper.unmount()
    })
    it("opens the exception links in a popover on click, without opening the card", async () => {
        const {wrapper, r} = await render(full)
        expect(document.body.querySelector('[data-exception="loose"]')).toBeNull()
        await wrapper.get('[data-slot="attention"] [data-exceptions]').trigger("click")
        await flushPromises()
        const popover = document.body.querySelector('[role="dialog"]')
        expect(popover?.querySelector('[data-exception="loose"]')?.textContent).toBe("10m")
        expect(popover?.querySelector('[data-exception="mounts"]')).not.toBeNull()
        expect(popover?.querySelector('[data-exception="egress"]')?.textContent).toBe("+1")
        expect(r.currentRoute.value.path).toBe("/")
        expect(wrapper.emitted("navigate")).toBeUndefined()
        wrapper.unmount()
    })
    it("has no exception icon at the baseline, leaving the slot's dash", async () => {
        const {wrapper} = await render(card)
        expect(wrapper.find("[data-exceptions]").exists()).toBe(false)
        expect(wrapper.get('[data-slot="attention"]').text()).toBe("—")
        wrapper.unmount()
    })
    it("stays without the Network card field, so no information is lost", async () => {
        const {wrapper} = await render(full, ALL.filter(f => f !== "network"))
        expect(wrapper.find('[data-slot="attention"] [data-exceptions]').exists()).toBe(true)
        wrapper.unmount()
    })
})
