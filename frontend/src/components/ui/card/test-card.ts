// Mounts one card with a router and a dashboard, for the tests of its regions.
import {flushPromises, mount} from "@vue/test-utils"
import {createMemoryHistory, createRouter} from "vue-router"
import {vi} from "vitest"
import {Dashboard, DASHBOARD} from "../../../dashboard"
import type {ClientMessage, ContainerRow, QuickAction, QuickKey, ServerMessage} from "../../../protocol"
import {PROTOCOL_VERSION} from "../../../protocol"
import type {SocketHandlers} from "../../../socket"
import {container, repoGroup, snapshotOf, type ContainerOverrides} from "../../../test-builders"
import ContainerCard from "../ContainerCard.vue"

export function quickAction(key: QuickKey, extra: Partial<QuickAction> = {}): QuickAction {
    return {id: `id-${key}`, label: key, section: "", danger: false, quick: key, target: "alpha-one", ...extra}
}

/** A connected dashboard whose sent messages are kept, and `receive` for the server's side. */
export function testDashboard() {
    const sent: ClientMessage[] = []
    let socket!: SocketHandlers
    const dashboard = new Dashboard(handlers => {
        socket = handlers
        return {start() {}, stop() {}, send(message) { sent.push(message); return true }}
    })
    dashboard.start()
    socket.onConnectionChange?.(true)
    socket.onMessage({type: "hello", v: PROTOCOL_VERSION, device_name: "browser", view_timeout_seconds: 70} as ServerMessage)
    return {dashboard, sent, receive: (message: object) => socket.onMessage(message as ServerMessage), connection: (up: boolean) => socket.onConnectionChange?.(up)}
}

/** Its conflicts are read, unlike those of a container without a Git reading. */
export const cardRow = (overrides: ContainerOverrides = {}): ContainerRow =>
    container("alpha-one", "alpha", {...overrides, card: {conflicts_known: true, ...overrides.card}})

export async function mountCard(row: ContainerRow, {quick = [], props = {}}: {quick?: QuickAction[]; props?: Record<string, unknown>} = {}) {
    const stub = {template: "<div />"}
    const router = createRouter({history: createMemoryHistory(), routes: [
        {path: "/", name: "front", component: stub},
        {path: "/containers/:name", name: "container", component: stub},
        {path: "/repos/:prefix/sessions/:agent/:sessionId", name: "session", component: stub},
    ]})
    await router.push("/")
    const server = testDashboard()
    server.dashboard.state.view = snapshotOf([repoGroup("alpha", row)]).view
    server.dashboard.state.cardActions = {[row.name]: quick}
    const openMounts = vi.fn()
    const card = mount(ContainerCard, {props: {row, prefix: "alpha", ...props}, attachTo: document.body,
        global: {plugins: [router], provide: {[DASHBOARD as symbol]: server.dashboard, "open-mounts": openMounts}}})
    await flushPromises()
    /** The next gather, in the card and in the shared state; `at` is when the host read it. */
    async function gather(next: ContainerRow, at?: string) {
        const {view} = snapshotOf([repoGroup("alpha", next)])
        server.dashboard.state.view = at ? {...view, gathered_at: at} : view
        await card.setProps({row: next})
        await flushPromises()
    }
    const requests = () => server.sent.filter(message => message.type === "run_menu_item").map(message => (message as {item_id: string}).item_id)
    return {card, router, ...server, openMounts, gather, requests}
}
