// The last known state after a lost connection or a failing state service:
// what it blocks, what lifts the block, and what must not outlive its scope.
import {beforeEach, describe, expect, it} from "vitest"
import {AWAITING_PAGE, NOT_CONNECTED, NOT_CONNECTED_NOTICE} from "./dashboard"
import type {ActionMenuItem, FrontPage} from "./protocol"
import {PROTOCOL_VERSION} from "./protocol"
import {flatMenuItems} from "./components/ui/menuTree"
import {quickAction, testDashboard} from "./components/ui/card/test-card"
import {container, repoGroup, snapshotOf} from "./test-builders"

const SERVICE_LOST = "waiting for the state service"
const page = (options: {seq?: number; stale?: string} = {}): FrontPage => snapshotOf([repoGroup("alpha", container("alpha-one"))], options)
const leaf = (id: string, extra: Partial<ActionMenuItem> = {}): ActionMenuItem => ({id, label: id, section: "", danger: false, target: "alpha-one", ...extra})
const menus = {
    type: "action_menus", v: PROTOCOL_VERSION, disabled: false,
    containers: {"alpha-one": [{label: "Lifecycle", items: [leaf("stop"), leaf("refused", {disabled: true, reason: "Not allowed"})]}, leaf("egress", {view: "egress"}), leaf("restart-session", {view: "restart-session"})]},
    card: {"alpha-one": [quickAction("net-strict"), quickAction("mounts", {view: "mounts"})]},
    repositories: {alpha: [leaf("new", {label: "New container…", context: "repository"})]},
    own_repositories: {alpha: [leaf("history", {view: "session-history"})]},
    own_sessions: {"alpha-one": [leaf("close", {view: "close-session"})]},
    global_actions: [leaf("prune"), leaf("help", {view: "help"})],
}

function live() {
    const server = testDashboard()
    server.receive(page())
    server.receive(menus)
    server.sent.length = 0
    return server
}
type Live = ReturnType<typeof live>
const runs = ({sent}: Live) => sent.filter(message => /^(run_|open_agent|close_agent|restart_agent|edit_)/.test(message.type))
const reasons = ({dashboard: {state}}: Live) => Object.fromEntries([
    ...flatMenuItems(state.actionMenus["alpha-one"]!), ...state.cardActions["alpha-one"]!, ...flatMenuItems(state.repositoryMenus.alpha!),
    ...flatMenuItems(state.ownRepositoryMenus.alpha!), ...flatMenuItems(state.ownSessionMenus["alpha-one"]!), ...flatMenuItems(state.globalActions),
].map(item => [item.id, item.disabled ? item.reason : null]))

beforeEach(() => { localStorage.clear(); sessionStorage.clear() })

describe("changes while the state is only the last known one", () => {
    it("stay blocked from a lost connection until a page says it is current", () => {
        const server = live(), {dashboard} = server
        expect(dashboard.mutationsBlocked).toBeNull()
        server.connection(false)
        expect(dashboard.mutationsBlocked).toBe(NOT_CONNECTED)
        expect(dashboard.state.view?.repos[0]?.containers[0]?.name).toBe("alpha-one")
        // The open socket, its greeting and new menus prove nothing about the state.
        server.connection(true)
        server.receive({type: "hello", v: PROTOCOL_VERSION, device_name: "browser", view_timeout_seconds: 70})
        server.receive(menus)
        expect(dashboard.mutationsBlocked).toBe(AWAITING_PAGE)
        expect(reasons(server).stop).toContain(AWAITING_PAGE)
        server.receive(page({stale: SERVICE_LOST}))
        expect(dashboard.mutationsBlocked).toBe(SERVICE_LOST)
        server.receive(page({seq: 2}))
        expect(dashboard.mutationsBlocked).toBeNull()
        expect(dashboard.staleReason).toBeNull()
    })

    it("close every run in every menu with the reason, and leave the views and the server's own refusals", () => {
        const server = live()
        const before = reasons(server)
        server.receive(page({stale: SERVICE_LOST}))
        const why = `Unavailable: ${SERVICE_LOST}`
        const blocked = {...before, stop: why, "id-net-strict": why, "restart-session": why, new: why, close: why, prune: why}
        expect(blocked).toMatchObject({refused: "Not allowed", egress: null, "id-mounts": null, history: null, help: null})
        expect(reasons(server)).toEqual(blocked)
        // Menus pushed meanwhile are closed as well; other ones open again with the page.
        server.receive(menus)
        expect(reasons(server)).toEqual(blocked)
        server.receive(page({seq: 2}))
        expect(reasons(server)).toEqual(before)
    })

    it.each<[string, (server: Live) => unknown]>([
        ["a menu item", ({dashboard}) => dashboard.runMenuItem("stop")],
        ["a bulk action", ({dashboard}) => dashboard.runBulkAction("stop", ["alpha-one"])],
        ["a bulk destroy", ({dashboard}) => dashboard.runBulkAction("destroy", ["alpha-one"])],
        ["a merge", ({dashboard}) => dashboard.runMerge(["alpha-one"], ["alpha-two"])],
    ])("refuse %s with a notice and never send it later", (_name, act) => {
        const server = live(), {dashboard} = server
        server.receive(page({stale: SERVICE_LOST}))
        act(server)
        expect(dashboard.state.actionNotice).toBe(`Nothing was sent: ${SERVICE_LOST}.`)
        expect(dashboard.state.destroyConfirmation).toBeNull()
        expect(dashboard.state.pendingActions).toEqual([])
        server.receive(page({seq: 2}))
        expect(runs(server)).toEqual([])
        act(server)
        if (dashboard.state.destroyConfirmation) dashboard.finishDestroyConfirmation(true)
        expect(runs(server)).toHaveLength(1)
    })

    it.each<[string, (server: Live) => Promise<unknown>]>([
        ["opening a session", ({dashboard}) => dashboard.openAgentSession("alpha-one", null, null)],
        ["closing a session", ({dashboard}) => dashboard.closeAgentSession("alpha-one", "s")],
        ["restarting a session", ({dashboard}) => dashboard.restartAgentSession("alpha-one", "s")],
        ["an orchestration edit", ({dashboard}) => dashboard.editOrchestration("alpha-one", {kind: "grant"})],
        ["a tracked menu item", ({dashboard}) => dashboard.runMenuItemTracked("stop", {label: "Stop", target: "alpha-one"})],
    ])("answer %s with the reason and never send it later", async (_name, act) => {
        const server = live()
        server.connection(false)
        await expect(act(server)).resolves.toEqual({reason: NOT_CONNECTED_NOTICE})
        server.connection(true)
        await expect(act(server)).resolves.toEqual({reason: `Nothing was sent: ${AWAITING_PAGE}.`})
        server.receive(page({seq: 2}))
        expect(runs(server)).toEqual([])
        void act(server)
        expect(runs(server)).toHaveLength(1)
    })

    it("keep an open destroy question unanswered until it may be answered", () => {
        const server = live(), {dashboard} = server
        dashboard.runBulkAction("destroy", ["alpha-one"])
        server.receive(page({stale: SERVICE_LOST}))
        dashboard.finishDestroyConfirmation(true)
        expect(dashboard.state.destroyConfirmation).toEqual({targets: ["alpha-one"]})
        server.receive(page({seq: 2}))
        expect(runs(server)).toEqual([])
        dashboard.finishDestroyConfirmation(true)
        expect(runs(server)).toMatchObject([{type: "run_bulk_action", verb: "destroy", targets: ["alpha-one"]}])
    })
})

describe("what the state no longer covers", () => {
    it("goes with the container: its menus, its destroy question and the marks' actions", () => {
        const server = live(), {dashboard} = server
        dashboard.runBulkAction("destroy", ["alpha-one"])
        server.receive({...page({seq: 2}), view: snapshotOf([repoGroup("alpha", container("alpha-two"))]).view})
        expect(dashboard.state.destroyConfirmation).toBeNull()
        expect(dashboard.state.actionMenus).not.toHaveProperty("alpha-one")
        expect(dashboard.state.cardActions).not.toHaveProperty("alpha-one")
        expect(dashboard.state.ownSessionMenus).not.toHaveProperty("alpha-one")
        expect(dashboard.state.repositoryMenus).toHaveProperty("alpha")
    })

    it("asks for the menus again, once: they are pushed only when they change", () => {
        const server = live()
        const asked = () => server.sent.filter(message => message.type === "get_action_menus").length
        server.receive(page({seq: 2}))
        expect(asked()).toBe(0)
        server.receive({...page({seq: 3}), view: snapshotOf([repoGroup("alpha", container("alpha-two"))]).view})
        expect(asked()).toBe(1)
    })

    it("goes with the repository", () => {
        const server = live(), {dashboard} = server
        server.receive(snapshotOf([repoGroup("beta", container("beta-one", "beta"))]))
        expect(dashboard.state.repositoryMenus).toEqual({})
        expect(dashboard.state.ownRepositoryMenus).toEqual({})
    })

    it("goes with the sign-in: the next one may see less", () => {
        const server = live(), {dashboard} = server
        dashboard.stop()
        expect(dashboard.state.view).toBeNull()
        expect(dashboard.state.actionMenus).toEqual({})
        expect(dashboard.state.cardActions).toEqual({})
        expect(dashboard.staleReason).toBeNull()
    })
})
