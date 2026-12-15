import {config} from "@vue/test-utils"
config.global.stubs.DialogPortal = {template: "<slot />"}
import {flushPromises, mount} from "@vue/test-utils"
import {getByRole, queryByRole} from "@testing-library/dom"
import {afterEach, beforeEach, describe, expect, it, vi} from "vitest"
import {nextTick} from "vue"
import {createMemoryHistory, createRouter} from "vue-router"
import {DASHBOARD, Dashboard, type SocketLike} from "../dashboard"
import type {ActionMenuItem, ClientMessage} from "../protocol"
import {PROTOCOL_VERSION} from "../protocol"
import {reloadSettings, updateSettings} from "../settings"
import type {SocketHandlers} from "../socket"
import {containerMenuItems, contextMenus, globalMenuItems} from "../test-data/contextMenus"
import FrontPage from "./FrontPage.vue"
import ReaderShortcuts from "../components/ReaderShortcuts.vue"
import {orchestrationView} from "../test-fixtures"

// The list keys of the terminal dashboard (#267): the cursor covers repository
// heading rows, Enter opens the cursor row's menu (or the bulk menu with marks),
// and a menu letter typed on the list is Enter plus that letter.
const leaf = (id: string, label: string, hotkey: string, extra: Partial<ActionMenuItem> = {}): ActionMenuItem =>
    ({id, label, hotkey, section: '', danger: false, ...extra})

function setup() {
    let handlers!: SocketHandlers
    const send = vi.fn((_message: ClientMessage) => true)
    const dashboard = new Dashboard((h): SocketLike => { handlers = h; return {start() {}, stop() {}, send} })
    dashboard.start()
    handlers.onConnectionChange?.(true)
    handlers.onMessage({type: "front_page", v: PROTOCOL_VERSION, view: orchestrationView()})
    const names = ["alpha-orch", "alpha-task-a", "alpha-task-b"]
    const menus = contextMenus({names})
    menus.containers!["alpha-orch"] = containerMenuItems("alpha-orch", "alpha", [
        leaf("orch-shell", "Open shell", "x"),
        leaf("orch-off", "Unavailable", "y", {disabled: true, reason: "No"}),
    ], globalMenuItems())
    menus.containers!["alpha-task-a"] = containerMenuItems("alpha-task-a", "alpha", [leaf("task-shell", "Open shell", "x")], globalMenuItems())
    handlers.onMessage(menus)
    const router = createRouter({history: createMemoryHistory(), routes: [
        {path: "/", component: FrontPage},
        {path: "/containers/:name", name: "container", component: {template: "<div />"}},
        {path: "/repos/:prefix", name: "repo", component: {template: "<div />"}},
        {path: "/repos/:prefix/sessions", name: "repo-sessions", component: {template: "<div />"}},
    ]})
    void router.push("/")
    const wrapper = mount(FrontPage, {attachTo: document.body, global: {plugins: [router], provide: {[DASHBOARD]: dashboard}}})
    const message = (value: Parameters<SocketHandlers['onMessage']>[0]) => handlers.onMessage(value)
    return {wrapper, router, send, message, dashboard}
}

async function settle() {
    for (let frame = 0; frame < 6; frame++) {
        await new Promise<void>(resolve => requestAnimationFrame(() => resolve()))
        await flushPromises()
    }
}

function press(key: string, target: EventTarget = document.activeElement ?? window) {
    const event = new KeyboardEvent("keydown", {key, bubbles: true, cancelable: true})
    target.dispatchEvent(event)
    return event
}

const sent = (send: ReturnType<typeof setup>["send"], type: string) => send.mock.calls.map(call => call[0]).filter(message => message.type === type)

describe("FrontPage list keys", () => {
    beforeEach(() => { reloadSettings(); updateSettings({containerLayout: "list", containerFilter: "all", detailsPaneOpen: false}) })
    afterEach(() => { document.body.innerHTML = "" })

    it("puts the repository heading row in the cursor and opens its menu with Enter", async () => {
        const {wrapper, router} = setup()
        try {
            await nextTick()
            press("j", window)
            await nextTick()
            expect(wrapper.get("tr.cursor").attributes("data-repo-heading")).toBe("alpha")
            expect(document.activeElement).toBe(wrapper.get('tr[data-repo-heading="alpha"]').element)
            expect(press("Enter").defaultPrevented).toBe(true)
            await settle()
            expect(getByRole(document.body, "menu", {name: "Actions for repository alpha"})).toBeTruthy()
            expect(router.currentRoute.value.path).toBe("/")
        } finally { wrapper.unmount() }
    })

    it("opens a container row's menu with Enter instead of the container page", async () => {
        const {wrapper, router} = setup()
        try {
            await nextTick()
            press("j", window); press("j"); await nextTick()
            expect(wrapper.get("tr.cursor").attributes("data-container")).toBe("alpha-orch")
            expect(press("Enter").defaultPrevented).toBe(true)
            await settle()
            expect(getByRole(document.body, "menu", {name: /^Actions for orch/})).toBeTruthy()
            expect(router.currentRoute.value.path).toBe("/")
        } finally { wrapper.unmount() }
    })

    it("opens the bulk menu with Enter while rows are marked, every verb with its letter", async () => {
        const {wrapper, send, message} = setup()
        try {
            await nextTick()
            press("j", window); press("j"); await nextTick()
            press(" "); await nextTick()
            const request = sent(send, "get_bulk_actions").at(-1) as {request_id: string}
            message({type: "bulk_actions", v: PROTOCOL_VERSION, request_id: request.request_id, actions: [
                {verb: "start", label: "Start", hotkey: "s"}, {verb: "stop", label: "Stop", hotkey: "H"}, {verb: "destroy", label: "Destroy…", danger: true, hotkey: "D"}]})
            await flushPromises()
            ;(wrapper.get('tr[data-container="alpha-orch"]').element as HTMLElement).focus()
            expect(press("Enter").defaultPrevented).toBe(true)
            await settle()
            const menu = getByRole(document.body, "menu", {name: "More selected container actions"})
            expect(Array.from(menu.querySelectorAll("[data-hotkey]")).map(row => row.getAttribute("data-hotkey"))).toEqual(["s", "H", "D"])
            expect(queryByRole(document.body, "menu", {name: /^Actions for orch/})).toBeNull()
        } finally { wrapper.unmount() }
    })

    it("reads letters from the shared menus: a container leaf runs and a submenu opens", async () => {
        const {wrapper, send} = setup()
        try {
            await nextTick()
            press("j", window); press("j"); await nextTick()
            expect(press("x").defaultPrevented).toBe(true)
            await settle()
            expect(sent(send, "run_menu_item").map(item => (item as {item_id: string}).item_id)).toEqual(["orch-shell"])
            expect(queryByRole(document.body, "menu")).toBeNull()
            ;(wrapper.get('tr[data-container="alpha-orch"]').element as HTMLElement).focus()
            expect(press(",").defaultPrevented).toBe(true)
            await settle()
            const menu = getByRole(document.body, "menu", {name: /^Actions for orch/})
            expect(menu.textContent).toContain("Session history")
        } finally { wrapper.unmount() }
    })

    it("ignores a letter no enabled root entry owns", async () => {
        const {wrapper, send} = setup()
        try {
            await nextTick()
            press("j", window); press("j"); await nextTick()
            for (const key of ["q", "y"]) {
                expect(press(key).defaultPrevented).toBe(false)
                await settle()
                expect(queryByRole(document.body, "menu")).toBeNull()
            }
            expect(sent(send, "run_menu_item")).toEqual([])
        } finally { wrapper.unmount() }
    })

    it("runs a repository entry by its letter on the heading row", async () => {
        const {wrapper, router} = setup()
        try {
            await nextTick()
            press("j", window); await nextTick()
            expect(press("v").defaultPrevented).toBe(true)
            await settle()
            expect(router.currentRoute.value.path).toBe("/repos/alpha/sessions")
        } finally { wrapper.unmount() }
    })

    it("honours only bulk letters while rows are marked", async () => {
        const {wrapper, send, message} = setup()
        try {
            await nextTick()
            press("j", window); press("j"); await nextTick()
            press(" "); await nextTick()
            const request = sent(send, "get_bulk_actions").at(-1) as {request_id: string}
            message({type: "bulk_actions", v: PROTOCOL_VERSION, request_id: request.request_id, actions: [{verb: "stop", label: "Stop", hotkey: "H"}]})
            await flushPromises()
            expect(press("x").defaultPrevented).toBe(false)
            await settle()
            expect(sent(send, "run_menu_item")).toEqual([])
            expect(queryByRole(document.body, "menu")).toBeNull()
            expect(press("H").defaultPrevented).toBe(true)
            expect(sent(send, "run_bulk_action").map(item => [(item as {verb: string}).verb, (item as {targets: string[]}).targets])).toEqual([["stop", ["alpha-orch"]]])
        } finally { wrapper.unmount() }
    })

    it("reads a bulk letter with focus on a button inside the selection bar", async () => {
        const {wrapper, send, message} = setup()
        try {
            await nextTick()
            press("j", window); press("j"); await nextTick()
            press(" "); await nextTick()
            const request = sent(send, "get_bulk_actions").at(-1) as {request_id: string}
            message({type: "bulk_actions", v: PROTOCOL_VERSION, request_id: request.request_id, actions: [{verb: "stop", label: "Stop", hotkey: "H"}]})
            await flushPromises()
            const button = wrapper.get(".floating-selection button").element as HTMLElement
            button.focus()
            expect(document.activeElement).toBe(button)
            expect(press("H").defaultPrevented).toBe(true)
            expect(sent(send, "run_bulk_action").map(item => (item as {verb: string}).verb)).toEqual(["stop"])
        } finally { wrapper.unmount() }
    })

    it("acts on the repository's menu for a letter typed on a control inside its heading row", async () => {
        const {wrapper, router} = setup()
        try {
            await nextTick()
            const control = wrapper.get("tr[data-repo-heading] :is(a[href], button, [tabindex]:not(tr))").element as HTMLElement
            control.focus()
            expect(document.activeElement).toBe(control)
            expect(press("v").defaultPrevented).toBe(true)
            await settle()
            expect(router.currentRoute.value.path).toBe("/repos/alpha/sessions")
        } finally { wrapper.unmount() }
    })

    it("leaves letters to the filter field and to an open cell editor", async () => {
        const {wrapper, send} = setup()
        const input = document.createElement("input")
        input.setAttribute("aria-label", "Container filter: text")
        document.body.append(input)
        try {
            await nextTick()
            press("j", window); press("j"); await nextTick()
            input.focus()
            expect(press("x", input).defaultPrevented).toBe(false)
            await settle()
            expect(sent(send, "run_menu_item")).toEqual([])
            const editor = document.createElement("div")
            editor.setAttribute("role", "menu")
            wrapper.get('tr[data-container="alpha-orch"]').element.append(editor)
            editor.tabIndex = -1
            editor.focus()
            expect(press("x", editor).defaultPrevented).toBe(false)
            await settle()
            expect(sent(send, "run_menu_item")).toEqual([])
        } finally { wrapper.unmount(); input.remove() }
    })

    it("reads letters on the focused card or heading in the cards layout", async () => {
        updateSettings({containerLayout: "cards"})
        const {wrapper, send, router} = setup()
        try {
            await nextTick()
            const card = wrapper.get('[data-container="alpha-orch"]').element as HTMLElement
            card.tabIndex = 0
            card.focus()
            expect(press("x").defaultPrevented).toBe(true)
            await settle()
            expect(sent(send, "run_menu_item").map(item => (item as {item_id: string}).item_id)).toEqual(["orch-shell"])
            // A link inside the card keeps Enter for itself.
            const link = card.querySelector<HTMLElement>("a[href]")!
            link.focus()
            expect(press("Enter").defaultPrevented).toBe(false)
            await settle()
            expect(queryByRole(document.body, "menu")).toBeNull()
            const heading = wrapper.get('[data-repo-heading="alpha"]').element as HTMLElement
            heading.focus()
            expect(press("v").defaultPrevented).toBe(true)
            await settle()
            expect(router.currentRoute.value.path).toBe("/repos/alpha/sessions")
        } finally { wrapper.unmount() }
    })

    it.each(["list", "cards"] as const)("acts on the row holding focus, not the cursor row, in the %s layout", async layout => {
        updateSettings({containerLayout: layout})
        const {wrapper, send} = setup()
        try {
            await nextTick()
            if (layout === "list") { press("j", window); press("j"); await nextTick() }
            else (wrapper.get('[data-container="alpha-orch"]').element as HTMLElement).focus()
            const row = wrapper.get('[data-container="alpha-task-a"]').element
            for (const inner of [row.querySelector<HTMLElement>("a[href]")!, row.querySelector<HTMLElement>("[data-row-menu]")!]) {
                send.mockClear()
                inner.focus()
                expect(press("x").defaultPrevented).toBe(true)
                await settle()
                expect(sent(send, "run_menu_item").map(item => (item as {item_id: string}).item_id)).toEqual(["task-shell"])
            }
        } finally { wrapper.unmount() }
    })

    it("leaves Enter, Space and letters to a focused control outside the list", async () => {
        const {wrapper, send} = setup()
        const titleButton = document.createElement("button")
        titleButton.textContent = "Notifications"
        document.body.prepend(titleButton)
        try {
            await nextTick()
            press("j", window); press("j"); await nextTick()
            expect(wrapper.get("tr.cursor").attributes("data-container")).toBe("alpha-orch")
            titleButton.focus()
            send.mockClear()
            for (const key of ["Enter", " ", "x"]) {
                expect(press(key).defaultPrevented).toBe(false)
                await settle()
            }
            expect(queryByRole(document.body, "menu")).toBeNull()
            expect(sent(send, "run_menu_item")).toEqual([])
            expect(sent(send, "get_bulk_actions")).toEqual([])
            expect(wrapper.find("[data-bulk-selection]").exists()).toBe(false)
        } finally { wrapper.unmount(); titleButton.remove() }
    })

    it("lists the list keys and the letter rule in the keyboard help", () => {
        const help = mount(ReaderShortcuts, {props: {open: true}, attachTo: document.body})
        try {
            const dialog = getByRole(document.body, "dialog", {name: "Keyboard shortcuts"})
            for (const text of ["Enter on the list", "bulk menu", "Menu letters on the list", "Enter plus that letter", "repository headings"]) {
                expect(dialog.textContent).toContain(text)
            }
        } finally { help.unmount() }
    })
})
