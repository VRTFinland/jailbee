// The card's exceptions (#200): an icon in the attention slot, shown only when
// the container deviates from its baseline (#267), whose popover holds the
// links built from the server's recorded `exceptions` sample.
import {flushPromises, mount} from "@vue/test-utils"
import {afterEach, describe, expect, it, vi} from "vitest"
import {createMemoryHistory, createRouter} from "vue-router"
import {type ContainerRow} from "../../protocol"
import {Dashboard} from "../../dashboard"
import {DASHBOARD} from "../../dashboard"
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
async function render(value: ContainerRow, path = "/", dashboard?: Dashboard, openMounts = vi.fn()) {
    const router = stubRouter()
    await router.push(path)
    await router.isReady()
    const card = mount(ContainerCard, {props: {row: value}, attachTo: document.body, global: {
        plugins: [router], ...(dashboard ? {provide: {[DASHBOARD as symbol]: dashboard, 'open-mounts': openMounts}} : {}),
    }})
    await flushPromises()
    return {card, router}
}
/** Opens the attention slot's exception popover and returns its body. */
async function popover(card: Awaited<ReturnType<typeof render>>["card"]) {
    await card.get('[data-slot="attention"] [data-exceptions]').trigger("click")
    await flushPromises()
    return document.body.querySelector<HTMLElement>('[role="dialog"]')!
}
const part = (root: HTMLElement, kind: string) => root.querySelector<HTMLElement>(`[data-exception="${kind}"]`)!

afterEach(() => { vi.unstubAllGlobals(); document.body.innerHTML = "" })

describe("Card exceptions", () => {
    it("is absent at the baseline, even with configured mounts that are all off", async () => {
        const {card} = await render(sample("work-base"))
        expect(card.find("[data-exceptions]").exists()).toBe(false)
        card.unmount()
    })
    it("keeps the icon in the attention slot whatever the field selection", async () => {
        for (const fields of [["cpu"], ["cpu", "inbox"]]) {
            const dashboard = new Dashboard(() => ({start() {}, stop() {}, send: () => true}))
            dashboard.state.cardSettings = {type: "card_settings", v: 1, card: fields, popup: null,
                fields: ["cpu", "inbox", "warnings", "network"].map(name => ({name, label: name, card_default: true, popup_default: true})), sync: "target"}
            const {card} = await render(sample("work-loose"), "/", dashboard)
            expect(card.get('[data-slot="attention"] [data-exceptions]').text()).toBe("1")
            card.unmount()
        }
    })
    it("shows a globe and the remaining time for a bounded loose network", async () => {
        const {card} = await render(sample("work-loose"))
        expect(card.get("[data-exceptions]").text()).toBe("1")
        const loose = part(await popover(card), "loose")
        expect(loose.textContent).toBe("42m")
        expect(loose.querySelector("svg")).not.toBeNull()
        expect(loose.getAttribute("title")).toBe("Network loose, 42 min left")
        card.unmount()
    })
    it("shows ∞ for a loose network with no expiry", async () => {
        const {card} = await render(sample("work-open"))
        const loose = part(await popover(card), "loose")
        expect(loose.textContent).toBe("∞")
        expect(loose.getAttribute("title")).toBe("Network loose, no expiry")
        card.unmount()
    })
    it("shows the server's mount letters, each coloured by its level with its own tooltip", async () => {
        const {card} = await render(sample("work-mounts"))
        const letters = [...part(await popover(card), "mounts").querySelectorAll(".mount-letter")]
        expect(letters.map(l => l.textContent).join("")).toBe("DSNKGL")
        expect(letters.map(l => l.getAttribute("data-level"))).toEqual(["hour", "off", "short", "hours", "long", "unbounded"])
        expect(letters.map(l => l.getAttribute("title"))).toEqual([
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
        expect([...(await popover(card)).querySelectorAll(".mount-letter")].map(l => l.textContent).join("")).toBe("dsnkgl")
        card.unmount()
    })
    it("shows a shield and the extra egress count with the entries in its tooltip", async () => {
        const {card} = await render(sample("work-egress"))
        expect(card.get("[data-exceptions]").text()).toBe("2")
        const body = await popover(card)
        const egress = part(body, "egress")
        expect(egress.textContent).toBe("+2")
        expect(egress.querySelector("svg")).not.toBeNull()
        expect(egress.getAttribute("title")).toBe("Extra egress entries: pypi.org, registry.npmjs.org")
        expect(body.querySelector('[data-exception="mounts"]')).toBeNull()
        expect(body.querySelector('[data-exception="loose"]')).toBeNull()
        card.unmount()
    })
    it("does not repeat a loose network in the attention slot", async () => {
        const {card} = await render(sample("work-loose"))
        expect(card.find('[data-slot="attention"] .network').exists()).toBe(false)
        card.unmount()
    })
})

describe("Card part actions", () => {
    it("opens the mounts editor without navigating", async () => {
        const dashboard = new Dashboard(() => ({start() {}, stop() {}, send: () => true}))
        dashboard.state.actionMenus = {"work-mounts": [{id: "mounts", label: "Mounts", section: "", danger: false, view: "mounts"}]}
        const openMounts = vi.fn()
        const {card, router} = await render(sample("work-mounts"), "/", dashboard, openMounts)
        part(await popover(card), "mounts").click()
        await flushPromises()
        expect(document.body.querySelector('[data-exception]')).toBeNull()
        expect(openMounts).toHaveBeenCalledExactlyOnceWith('work-mounts')
        expect(router.currentRoute.value.path).toBe("/")
        card.unmount()
    })
})

describe('Fixed card part actions', () => {
    it('keeps exceptions inspectable and obeys the server menu on update', async () => {
        const name = 'work-mounts'
        const dashboard = new Dashboard(() => ({start() {}, stop() {}, send: () => true}))
        const mounts = {id: 'mounts', label: 'Mounts', section: '', danger: false, view: 'mounts' as const}
        dashboard.state.actionMenus = {[name]: [{...mounts, disabled: true}]}
        const openMounts = vi.fn()
        const {card, router} = await render(sample(name), '/', dashboard, openMounts)
        await card.setProps({fixed: true})
        const opener = card.get('[role="group"][aria-label="Access"] button')
        expect(opener.attributes('aria-label')).toContain('mounts attached: docs, npm, kube, gh, legacy')
        await opener.trigger('click')
        await flushPromises()
        const dialog = () => document.body.querySelector<HTMLElement>('[role="dialog"]')!
        expect(part(dialog(), 'mounts').tagName).toBe('SPAN')
        expect(part(dialog(), 'mounts').textContent).toBe('DSNKGL')
        part(dialog(), 'mounts').click()
        expect(openMounts).not.toHaveBeenCalled()
        dashboard.state.actionMenus = {[name]: [mounts]}
        await flushPromises()
        expect(part(dialog(), 'mounts').tagName).toBe('BUTTON')
        part(dialog(), 'mounts').click()
        await flushPromises()
        expect(openMounts).toHaveBeenCalledExactlyOnceWith(name)
        expect(card.emitted('navigate')).toHaveLength(1)
        expect(router.currentRoute.value.path).toBe('/')
        card.unmount()
    })
})

describe("Card part availability", () => {
    it.each([["work-mounts", "mounts"], ["work-loose", "loose"], ["work-egress", "egress"]])("%s has no action without a menu entry", async (name, kind) => {
        const {card} = await render(sample(name))
        expect(part(await popover(card), kind).tagName).toBe('SPAN')
        card.unmount()
    })
    it.each([["work-loose", "loose"], ["work-egress", "egress"]])("%s opens egress without opening the card", async (name, kind) => {
        const dashboard = new Dashboard(() => ({start() {}, stop() {}, send: () => true}))
        dashboard.state.actionMenus = {[name]: [{label: 'Network', items: [{id: 'egress', label: 'Egress', section: '', danger: false, view: 'egress'}]}]}
        const {card, router} = await render(sample(name), '/', dashboard)
        await card.setProps({compact: true, breadcrumb: true})
        part(await popover(card), kind).click()
        await flushPromises()
        expect(document.body.querySelector('[role="dialog"]')?.textContent).toContain('Egress')
        expect(card.emitted('open')).toBeUndefined()
        expect(card.emitted('navigate')).toHaveLength(1)
        expect(router.currentRoute.value.path).toBe('/')
        card.unmount()
    })
})

describe("Container details exceptions section", () => {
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
        expect(section.text()).toContain("Extra egress: none")
        const loose = await details("work-loose")
        expect(loose.find('[data-section="exceptions"]').text()).not.toContain("Network:")
        expect(loose.get('[data-section="exceptions"]').text()).toContain("Mounts: none")
        const egress = await details("work-egress")
        expect(egress.findAll('[data-section="exceptions"] [data-egress] li').map(li => li.text())).toEqual(["pypi.org", "registry.npmjs.org"])
    })
})
