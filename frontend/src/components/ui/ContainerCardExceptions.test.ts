// The card's exception row (#200): shown only when the container deviates
// from its baseline, from the server's recorded `exceptions` sample.
import {flushPromises, mount} from "@vue/test-utils"
import {afterEach, describe, expect, it, vi} from "vitest"
import {createMemoryHistory, createRouter} from "vue-router"
import {PROTOCOL_VERSION, type ClientMessage, type ContainerRow} from "../../protocol"
import {Dashboard} from "../../dashboard"
import {DASHBOARD} from "../../dashboard"
import type {SocketHandlers} from "../../socket"
import ContainerCard from "./ContainerCard.vue"
import samples from "../../test-data/protocol-samples.json"

const sample = (name: string) =>
    (samples.front_pages.exceptions as {repos: {containers: ContainerRow[]}[]}).repos[0]!.containers.find(c => c.name === name)!

function stubRouter() {
    const stub = {template: "<div />"}
    return createRouter({history: createMemoryHistory(), routes: [
        {path: "/", name: "front", component: stub},
        {path: "/repos/:prefix", name: "repo", component: stub},
        {path: "/containers/:name", name: "container", component: stub},
        {path: "/repos/:prefix/sessions/:agent/:sessionId", name: "session", component: stub},
    ]})
}
async function render(value: ContainerRow, path = "/", dashboard?: Dashboard) {
    const router = stubRouter()
    await router.push(path)
    await router.isReady()
    const card = mount(ContainerCard, {props: {row: value}, attachTo: document.body, global: {
        plugins: [router], ...(dashboard ? {provide: {[DASHBOARD as symbol]: dashboard}} : {}),
    }})
    await flushPromises()
    return {card, router}
}

afterEach(() => { vi.unstubAllGlobals(); document.body.innerHTML = "" })

describe("Card exception row", () => {
    it("is absent at the baseline, even with configured mounts that are all off", async () => {
        const {card} = await render(sample("work-base"))
        expect(card.find("[data-exceptions]").exists()).toBe(false)
        card.unmount()
    })
    it("shows a globe and the remaining time for a bounded loose network", async () => {
        const {card} = await render(sample("work-loose"))
        const loose = card.get('[data-exceptions] [data-exception="loose"]')
        expect(loose.text()).toBe("42m")
        expect(loose.find("svg").exists()).toBe(true)
        expect(loose.attributes("title")).toBe("Network loose, 42 min left")
        card.unmount()
    })
    it("shows ∞ for a loose network with no expiry", async () => {
        const {card} = await render(sample("work-open"))
        const loose = card.get('[data-exception="loose"]')
        expect(loose.text()).toBe("∞")
        expect(loose.attributes("title")).toBe("Network loose, no expiry")
        card.unmount()
    })
    it("shows the server's mount letters, each coloured by its level with its own tooltip", async () => {
        const {card} = await render(sample("work-mounts"))
        const letters = card.findAll('[data-exception="mounts"] .mount-letter')
        expect(letters.map(l => l.text()).join("")).toBe("DSNKGL")
        expect(letters.map(l => l.attributes("data-level"))).toEqual(["hour", "off", "short", "hours", "long", "unbounded"])
        expect(letters.map(l => l.attributes("title"))).toEqual([
            "docs — attached, 42 min left",
            "ssh — off",
            "npm — attached, 5 min left",
            "kube — attached, 2h left",
            "gh — attached, 5h left",
            "legacy — attached, no expiry (not in the repo config)",
        ])
        card.unmount()
    })
    it("uses the letters the server sends, never derived from the kind", async () => {
        const value = sample("work-mounts")
        const mounts = value.card!.exceptions!.mounts.map(m => ({...m, letter: m.letter.toLowerCase()}))
        const {card} = await render({...value, card: {...value.card!, exceptions: {...value.card!.exceptions!, mounts}}})
        expect(card.findAll(".mount-letter").map(l => l.text()).join("")).toBe("dsnkgl")
        card.unmount()
    })
    it("shows a shield and the extra egress count with the entries in its tooltip", async () => {
        const {card} = await render(sample("work-egress"))
        const egress = card.get('[data-exception="egress"]')
        expect(egress.text()).toBe("+2")
        expect(egress.find("svg").exists()).toBe(true)
        expect(egress.attributes("title")).toBe("Extra egress entries: pypi.org, registry.npmjs.org")
        expect(card.find('[data-exception="mounts"]').exists()).toBe(false)
        expect(card.find('[data-exception="loose"]').exists()).toBe(false)
        card.unmount()
    })
    it("does not repeat a loose network in the attention slot", async () => {
        const {card} = await render(sample("work-loose"))
        expect(card.find('[data-slot="attention"] .network').exists()).toBe(false)
        card.unmount()
    })
})

describe("Mount letters open the side panel at its mounts section", () => {
    function liveDashboard() {
        let handlers!: SocketHandlers
        const send = vi.fn<(message: ClientMessage) => void>()
        const dashboard = new Dashboard(h => { handlers = h; return {start() {}, stop() {}, send} })
        dashboard.start()
        handlers.onConnectionChange?.(true)
        return {dashboard, send, handlers: () => handlers}
    }
    it("a compact card in a session links to the repository panel before its enclosing popup unmounts", async () => {
        const router = stubRouter()
        await router.push("/repos/work/sessions/claude/old")
        await router.isReady()
        const card = mount(ContainerCard, {props: {row: sample("work-mounts"), prefix: "work", compact: true}, global: {plugins: [router]}})
        await card.get('[data-exception="mounts"]').trigger("click")
        await flushPromises()
        expect(router.currentRoute.value.path).toBe("/repos/work")
        expect(router.currentRoute.value.query).toEqual({details: "work-mounts", section: "mounts"})
        expect(card.emitted("navigate")).toHaveLength(1)
        card.unmount()
    })
    it("a tap on the letters puts the panel and its mounts section in the route and scrolls there", async () => {
        vi.stubGlobal("innerWidth", 390)
        const scrolled: string[] = []
        const original = Element.prototype.scrollIntoView
        Element.prototype.scrollIntoView = function (this: Element) { scrolled.push(this.id) }
        try {
            const {dashboard, send, handlers} = liveDashboard()
            const value = sample("work-mounts")
            const {card, router} = await render(value, "/", dashboard)
            await card.get('[data-exception="mounts"]').trigger("click")
            await flushPromises()
            expect(router.currentRoute.value.query).toEqual({details: "work-mounts", section: "mounts"})
            const request = send.mock.calls.map(([m]) => m).find(m => m.type === "container_details")!
            handlers().onMessage({type: "container_details", v: PROTOCOL_VERSION, request_id: request.request_id,
                details: {name: "work-mounts", card: value.card!, history: [], uptime_seconds: 90, base_image: null, mode: "clone"}})
            await flushPromises()
            const section = document.getElementById("container-work-mounts-mounts")
            expect(section?.textContent).toContain("docs — attached, 42 min left")
            expect(scrolled).toEqual(["container-work-mounts-mounts"])
            ;(document.querySelector('button[aria-label="Close container details"]') as HTMLButtonElement).click()
            await flushPromises()
            expect(router.currentRoute.value.query).toEqual({})
            card.unmount()
            dashboard.stop()
        } finally {
            Element.prototype.scrollIntoView = original
        }
    })
})

describe("Side panel exceptions section", () => {
    async function details(name: string, fields: string[] | null = []) {
        const {default: ContainerDetails} = await import("./ContainerDetails.vue")
        const value = sample(name)
        return mount(ContainerDetails, {props: {details: {name, card: value.card!, history: [], uptime_seconds: null, base_image: null, mode: "clone"}, fields}, global: {plugins: [stubRouter()]}})
    }
    it("lists every exception in full, whatever the field selection", async () => {
        const mounts = await details("work-mounts")
        const section = mounts.get('[data-section="exceptions"]')
        expect(section.get('[data-section="mounts"]').attributes("id")).toBe("container-work-mounts-mounts")
        expect(section.findAll('[data-section="mounts"] li').map(li => li.text())).toEqual([
            "D docs — attached, 42 min left", "S ssh — off", "N npm — attached, 5 min left",
            "K kube — attached, 2h left", "G gh — attached, 5h left", "L legacy — attached, no expiry (not in the repo config)"])
        expect(section.text()).toContain("Network: strict")
        expect(section.text()).toContain("Extra egress: none")
        const loose = await details("work-loose")
        expect(loose.get('[data-section="exceptions"]').text()).toContain("Network: loose, 42 min left")
        expect(loose.get('[data-section="exceptions"]').text()).toContain("Mounts: none")
        const egress = await details("work-egress")
        expect(egress.findAll('[data-section="exceptions"] [data-egress] li').map(li => li.text())).toEqual(["pypi.org", "registry.npmjs.org"])
    })
})
