import {flushPromises, mount} from "@vue/test-utils"
import userEvent from "@testing-library/user-event"
import {getByRole, queryByRole} from "@testing-library/dom"
import {afterEach, describe, expect, it} from "vitest"
import {createMemoryHistory} from "vue-router"
import {Dashboard, DASHBOARD} from "../../dashboard"
import {createAppRouter} from "../../router"
import type {ActionMenuEntry, ClientMessage, ContainerRow} from "../../protocol"
import {MENU_SECTIONS} from "../../test-fixtures"
import ContainerCard from "./ContainerCard.vue"

const row: ContainerRow = {
    name: "alpha", short_name: "alpha", agent: null, state: "Running", phase: null,
    cells: ["alpha"], depth: 0, orchestrator: false, child_count: 0, child: null,
}

// The server groups the terminal dashboard's way: a leaf, or a labelled group of leaves.
const menu: ActionMenuEntry[] = [
    {id: "sessions", label: "Sessions", section: "", danger: false, icon: "sessions", view: "sessions"},
    {label: "Git", icon: "git", items: [
        {id: "pull-id", label: "Send commits to host", section: "", danger: false, icon: "git-pull"},
        {id: "diff-id", label: "Show diff", section: "", danger: false, icon: "git-diff"},
    ]},
    {id: "destroy-id", label: "Destroy", section: "", danger: true, icon: "destroy"},
]

afterEach(() => { document.body.innerHTML = "" })

async function openCardMenu() {
    const sent: ClientMessage[] = []
    const dashboard = new Dashboard(() => ({start() {}, stop() {}, send(message: ClientMessage) { sent.push(message) }}))
    dashboard.state.connected = true
    dashboard.start()
    dashboard.state.actionMenus = {alpha: menu}
    dashboard.state.menuSections = MENU_SECTIONS
    const card = mount(ContainerCard, {props: {row}, attachTo: document.body, global: {plugins: [createAppRouter(createMemoryHistory())], provide: {[DASHBOARD]: dashboard}}})
    await card.get('[aria-label="Actions for alpha"]').trigger("click")
    await flushPromises()
    return {card, sent}
}

describe("container card grouped actions", () => {
    it("shows a group as a submenu row instead of its leaves", async () => {
        const {card} = await openCardMenu()
        expect(getByRole(document.body, "menuitem", {name: "Git"})).toBeTruthy()
        expect(queryByRole(document.body, "menuitem", {name: "Send commits to host"})).toBeNull()
        card.unmount()
    })

    it("runs the nested leaf that was chosen", async () => {
        const {card, sent} = await openCardMenu()
        const user = userEvent.setup()
        await user.click(getByRole(document.body, "menuitem", {name: "Git"}))
        await flushPromises()
        await user.click(getByRole(document.body, "menuitem", {name: "Show diff"}))
        await flushPromises()
        expect(sent.filter(message => message.type === "run_menu_item")).toMatchObject([{item_id: "diff-id"}])
        card.unmount()
    })

    it("opens the egress panel for a nested egress leaf instead of running a command", async () => {
        menu.splice(2, 0, {label: "Network", icon: "network", items: [
            {id: "egress-id", label: "Egress…", section: "", danger: false, icon: "egress", view: "egress"},
        ]})
        try {
            const {card, sent} = await openCardMenu()
            const user = userEvent.setup()
            await user.click(getByRole(document.body, "menuitem", {name: "Network"}))
            await flushPromises()
            await user.click(getByRole(document.body, "menuitem", {name: "Egress…"}))
            await flushPromises()
            expect(sent.filter(message => message.type === "run_menu_item")).toEqual([])
            expect(getByRole(document.body, 'dialog', {name: 'Egress for alpha'})).toBeTruthy()
            card.unmount()
        } finally {
            menu.splice(2, 1)
        }
    })
})
