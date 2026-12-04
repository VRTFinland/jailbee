// The whole app over a fake wire: snapshots, action menus and close codes
// arrive as the server sends them (see test-harness.ts).
import {flushPromises, type VueWrapper} from "@vue/test-utils"
import {describe, expect, it, vi} from "vitest"
import {actionMenus, container, repoGroup, snapshotOf} from "./test-builders"
import samples from "./test-data/protocol-samples.json"
import {mountApp} from "./test-harness"
import {flatMenuItems} from "./components/ui/menuTree"
import type {ActionMenuItem, ActionMenus} from "./protocol"

const DEFAULT_MENUS = samples.action_menus as ActionMenus
/** The server's own menu items for `alpha-one` (default policy), by label. */
// The named leaves, wherever the server nests them, as a flat menu.
const items = (...labels: string[]) => flatMenuItems(DEFAULT_MENUS.containers!["alpha-one"]!).filter(item => labels.includes(item.label)) as ActionMenuItem[]

async function openCardMenu(wrapper: VueWrapper, name: string) {
    await wrapper.get(`button[aria-label="Actions for ${name}"]`).trigger("click")
    await flushPromises()
    return [...document.querySelectorAll<HTMLElement>('[role="menuitem"]')]
}

describe("front page snapshots", () => {
    it("adds, changes and removes containers in place without navigating", async () => {
        const reload = vi.fn()
        vi.stubGlobal("location", {...location, reload})
        const {wrapper, router, server} = await mountApp("/")
        await server.deliver(snapshotOf())
        expect(wrapper.text()).toContain("No repositories.")
        // A row is found by its link's accessible name, the container's short name.
        const row = (short: string) => wrapper.findAll("li").find(li => li.findAll("a").some(a => a.attributes("aria-label") === short))

        await server.deliver(snapshotOf([repoGroup("work", container("work-main", "work"))]))
        expect(row("main")).toBeDefined()

        await server.deliver(snapshotOf([repoGroup("work", container("work-main", "work", {state: "Stopped"}), container("work-next", "work"))], {seq: 2}))
        expect(row("main")!.get(".phase").attributes("aria-label")).toBe("stopped")
        expect(row("next")).toBeDefined()

        await server.deliver(snapshotOf([repoGroup("work", container("work-next", "work"))], {seq: 3}))
        expect(row("main")).toBeUndefined()
        expect(wrapper.findAll("li[data-container]")).toHaveLength(1)

        await server.deliver(snapshotOf([repoGroup("work")], {seq: 4}))
        expect(wrapper.text()).toContain("No containers.")
        expect(wrapper.findAll("li[data-container]")).toHaveLength(0)
        expect(router.currentRoute.value.fullPath).toBe("/")
        expect(reload).not.toHaveBeenCalled()
        expect(server.sockets).toHaveLength(1)
    })
})

describe("card git counts", () => {
    it("uses each container's own sync target counts", async () => {
        const {wrapper, server} = await mountApp("/")
        // As the server sends `git_counts` (see test-builders.test.ts).
        const page = samples.front_pages.git_counts
        await server.deliver({type: "front_page", view: page as never})
        const facts = wrapper.findAll("[aria-label^='Git']")
        const fact = (label: RegExp) => facts.filter(f => label.test(f.attributes("aria-label")!))
        expect(fact(/^Git.*: ahead 1, behind 123$/).map(f => f.text())).toEqual([expect.stringContaining("↑1 ↓123")])
        expect(fact(/^Git.*: ahead 123, behind 2$/).map(f => f.text())).toEqual([expect.stringContaining("↑123 ↓2")])
    })
})

describe("card actions", () => {
    it("shows a host policy refusal as a failed notification, not a success", async () => {
        const {wrapper, server} = await mountApp("/")
        await server.deliver(
            snapshotOf([repoGroup("alpha", container("alpha-one"))]),
            actionMenus({"alpha-one": items("Files", "Sessions", "Restart")}, {sections: DEFAULT_MENUS.sections}),
        )
        const restart = (await openCardMenu(wrapper, "one")).find(item => item.querySelector('.ui-menu-label')?.firstChild?.textContent?.trim() === "Restart")
        restart!.click()
        await flushPromises()
        const [run] = server.sent("run_menu_item")
        expect(run).toMatchObject({item_id: "Restart"})
        await server.deliver(
            {type: "action_started", request_id: run!.request_id, entry_id: 1},
            {type: "action_rejected", request_id: run!.request_id, reason: "Command refused by remote.web.commands"},
        )
        const trigger = wrapper.get("button.quick-trigger")
        expect(trigger.find('.menu-button-dot[data-severity="failed"]').exists()).toBe(true)
        expect(wrapper.get('.action-announcer[aria-live="polite"]').text()).toBe("Action refused: Command refused by remote.web.commands")

        await trigger.trigger("click")
        await flushPromises()
        await wrapper.findAll('button').find(button => button.text().startsWith('All notifications ('))!.trigger("click")
        await flushPromises()
        const sheet = wrapper.get('[role="dialog"][aria-label="Notifications"]')
        expect(sheet.text()).toContain("Command refused by remote.web.commands")
        expect(wrapper.text()).not.toContain("restart alpha-one completed")
        await wrapper.get('[aria-label="Close notifications"]').trigger("click")
        await new Promise(resolve => setTimeout(resolve, 20))
        await flushPromises()
        expect(wrapper.find('[role="dialog"][aria-label="Notifications"]').exists()).toBe(false)
        expect(document.activeElement).toBe(wrapper.get("button.quick-trigger").element)
    })

    it("offers the default policy's card actions without marking an idle queue", async () => {
        const {wrapper, server} = await mountApp("/")
        // The menus the server sends under the default `remote.web` policy.
        await server.deliver(snapshotOf([repoGroup("alpha", container("alpha-one"))]), DEFAULT_MENUS)
        const menu = await openCardMenu(wrapper, "one")
        // More than the Files and Sessions views a disabled policy leaves.
        expect(menu.map(item => item.getAttribute('aria-label') || item.querySelector('.ui-menu-label')?.firstChild?.textContent?.trim() || item.textContent?.trim())).toEqual(expect.arrayContaining(["Files · F", "Sessions · e", "Lifecycle"]))
        document.activeElement!.dispatchEvent(new KeyboardEvent("keydown", {key: "Escape", bubbles: true}))
        await flushPromises()
        expect(document.querySelectorAll('[role="menuitem"]')).toHaveLength(0)
        // An empty queue marks nothing on the menu button.
        expect(wrapper.findAll(".menu-button-dot, .menu-button-ring")).toHaveLength(0)
    })
})

describe("a stale client", () => {
    it("reloads once on a protocol mismatch, then offers a manual reload", async () => {
        const reload = vi.fn()
        vi.stubGlobal("location", {...location, reload})
        const first = await mountApp("/", {connect: false})
        await first.server.closeSocket(4002)
        expect(reload).toHaveBeenCalledTimes(1)
        expect(first.wrapper.find('[role="alert"]').exists()).toBe(false)
        first.wrapper.unmount()

        // The reloaded page is still served stale assets.
        const second = await mountApp("/", {connect: false})
        await second.server.closeSocket(4002)
        expect(reload).toHaveBeenCalledTimes(1)
        expect(second.wrapper.get('[role="alert"]').text()).toBe("This page is out of date; reload.")
        const button = second.wrapper.findAll("button").find(b => b.text() === "Reload")!
        await button.trigger("click")
        expect(reload).toHaveBeenCalledTimes(2)
    })

    it("offers a manual reload at once when tab storage is blocked", async () => {
        const reload = vi.fn()
        vi.stubGlobal("location", {...location, reload})
        const {wrapper, server} = await mountApp("/", {connect: false})
        const blocked = () => { throw new DOMException("Storage blocked", "SecurityError") }
        vi.stubGlobal("sessionStorage", {getItem: blocked, setItem: blocked, removeItem: blocked, clear: () => {}})
        await server.closeSocket(4002)
        expect(reload).not.toHaveBeenCalled()
        expect(wrapper.get('[role="alert"]').text()).toBe("This page is out of date; reload.")
    })
})

describe("public pages", () => {
    it.each(["/login", "/setup"])("%s has no quick settings menu over its form", async path => {
        const {wrapper} = await mountApp(path, {signedIn: false, fetch: {"/api/mode": {mode: path === "/setup" ? "setup" : "dashboard"}}})
        expect(wrapper.find("main h1").exists()).toBe(true)
        expect(wrapper.find("main input").exists()).toBe(true)
        expect(wrapper.find(".quick-trigger").exists()).toBe(false)
        expect(wrapper.find('[aria-label="Quick settings"]').exists()).toBe(false)
    })
})
