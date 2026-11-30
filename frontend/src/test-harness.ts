// A whole signed-in app for component tests: the real App, router, Dashboard
// and DashboardSocket over a fake WebSocket, and a fetch router for REST.
//
//   const app = await mountApp("/repos/alpha", {fetch: {"/api/repos/alpha/sessions": list}})
//   app.server.deliver(snapshotOf([...]))
//   expect(app.server.sent("run_menu_item")).toHaveLength(1)
//
// Messages are delivered as JSON text through the socket's real handlers, so
// close codes, `hello` handling and the reload guard behave as in a browser.
// Importing this module registers an afterEach that unmounts what it mounted.
import {config, flushPromises, mount, type VueWrapper} from "@vue/test-utils"
import {afterEach, vi, type Mock} from "vitest"
import {createMemoryHistory, type Router} from "vue-router"
import {clearToken, setToken} from "./api"
import App from "./App.vue"
import {DASHBOARD, Dashboard} from "./dashboard"
import {PROTOCOL_VERSION, type ClientMessage, type ServerMessage} from "./protocol"
import {createAppRouter, takeResumePath} from "./router"
import {reloadSettings} from "./settings"
import {DashboardSocket} from "./socket"

// Portalled dialogs render in place, so `wrapper` finds them.
config.global.stubs.DialogPortal = {template: "<slot />"}

/** A server message as a test writes it: `v` defaults to the client's protocol version. */
export type Wire<T = ServerMessage> = T extends unknown ? Omit<T, "v"> & {v?: number} : never

export class FakeWebSocket {
    static readonly CONNECTING = 0
    static readonly OPEN = 1
    static readonly CLOSING = 2
    static readonly CLOSED = 3
    readyState = FakeWebSocket.CONNECTING
    readonly sent: ClientMessage[] = []
    onopen: (() => void) | null = null
    onmessage: ((event: MessageEvent<string>) => void) | null = null
    onclose: ((event: CloseEvent) => void) | null = null
    constructor(readonly url: string) {}
    send(data: string): void {
        if (this.readyState === FakeWebSocket.CONNECTING) throw new DOMException("WebSocket is still CONNECTING", "InvalidStateError")
        if (this.readyState === FakeWebSocket.OPEN) this.sent.push(JSON.parse(data) as ClientMessage)
    }
    close(): void {
        this.readyState = FakeWebSocket.CLOSED
    }
}

/** The server end of every socket the page opens. */
export interface FakeServer {
    readonly sockets: FakeWebSocket[]
    /** The newest socket. */
    readonly socket: FakeWebSocket
    /** Opens the newest socket and answers its `auth` with `hello`. */
    connect(hello?: Partial<Wire<Extract<ServerMessage, {type: "hello"}>>>): Promise<void>
    deliver(...messages: Wire[]): Promise<void>
    /** The server closes the newest socket with `code` (4001 login, 4002 protocol, 4003 setup). */
    closeSocket(code?: number): Promise<void>
    /** Client messages over every socket, optionally only one type. */
    sent<T extends ClientMessage["type"]>(type?: T): Extract<ClientMessage, {type: T}>[]
}

export function fakeServer(): FakeServer {
    const sockets: FakeWebSocket[] = []
    vi.stubGlobal("WebSocket", class extends FakeWebSocket {
        constructor(url: string) {
            super(url)
            sockets.push(this)
        }
    })
    const newest = () => {
        const socket = sockets.at(-1)
        if (!socket) throw new Error("the page opened no WebSocket")
        return socket
    }
    return {
        sockets,
        get socket() { return newest() },
        async connect(hello = {}) {
            const socket = newest()
            socket.readyState = FakeWebSocket.OPEN
            socket.onopen?.()
            await this.deliver({type: "hello", device_name: "boox", ...hello})
        },
        async deliver(...messages) {
            const socket = newest()
            for (const message of messages) {
                socket.onmessage?.({data: JSON.stringify({v: PROTOCOL_VERSION, ...message})} as MessageEvent<string>)
            }
            await flushPromises()
        },
        async closeSocket(code = 1006) {
            const socket = newest()
            socket.readyState = FakeWebSocket.CLOSED
            socket.onclose?.({code} as CloseEvent)
            await flushPromises()
        },
        sent(type) {
            const all = sockets.flatMap(socket => socket.sent)
            return (type ? all.filter(message => message.type === type) : all) as never
        },
    }
}

export type Reply = unknown | Response | ((url: string, init?: RequestInit) => unknown | Response | Promise<unknown>)

function respond(value: unknown): Response {
    return value instanceof Response ? value : Response.json(value)
}

/**
 * A `fetch` that answers by request path (with its query, as the app sends it):
 * an exact key first, else the first matching pattern. `/api/mode` answers
 * dashboard mode unless routed; anything else is a 404, as the server answers
 * an unknown session. A function reply may return a `Response` or a body.
 */
export function fetchRouter(routes: Record<string, Reply> = {}, patterns: [RegExp, Reply][] = []): Mock<typeof globalThis.fetch> {
    return vi.fn<typeof globalThis.fetch>(async (input, init) => {
        const url = String(input instanceof Request ? input.url : input)
        const reply = url in routes ? routes[url] : patterns.find(([pattern]) => pattern.test(url))?.[1]
        if (reply === undefined) {
            return url === "/api/mode" ? Response.json({mode: "dashboard"}) : Response.json({detail: "Not found"}, {status: 404})
        }
        return respond(typeof reply === "function" ? await reply(url, init) : reply)
    })
}

/** The request paths `fetch` was called with. */
export function requested(fetch: Mock<typeof globalThis.fetch>): string[] {
    return fetch.mock.calls.map(([input]) => String(input instanceof Request ? input.url : input))
}

export interface MountedApp {
    wrapper: VueWrapper
    router: Router
    dashboard: Dashboard
    server: FakeServer
    fetch: Mock<typeof globalThis.fetch>
    /** Navigates and lets the new view load. */
    go(path: string): Promise<void>
}

const mounted: VueWrapper[] = []

/**
 * Mounts the signed-in app at `path`. `storage` seeds localStorage first (the
 * device settings, e.g. `{"jailbee.displayProfile": "eink"}`); the socket is
 * connected with `hello` unless `connect` is false.
 */
export async function mountApp(path: string, options: {
    fetch?: Mock<typeof globalThis.fetch> | Record<string, Reply>
    storage?: Record<string, string>
    signedIn?: boolean
    connect?: boolean
} = {}): Promise<MountedApp> {
    for (const [key, value] of Object.entries(options.storage ?? {})) localStorage.setItem(key, value)
    reloadSettings()
    if (options.signedIn !== false) setToken("tok")
    const fetch = typeof options.fetch === "function" ? options.fetch : fetchRouter(options.fetch)
    vi.stubGlobal("fetch", fetch)
    const server = fakeServer()
    const dashboard = new Dashboard(handlers => new DashboardSocket(handlers))
    const router = createAppRouter(createMemoryHistory())
    await router.push(path)
    await router.isReady()
    const wrapper = mount(App, {attachTo: document.body, global: {plugins: [router], provide: {[DASHBOARD]: dashboard}}})
    mounted.push(wrapper)
    await flushPromises()
    if (options.connect !== false && server.sockets.length) await server.connect()
    return {
        wrapper, router, dashboard, server, fetch,
        async go(next) {
            await router.push(next)
            await flushPromises()
        },
    }
}

afterEach(() => {
    // A test may unmount one itself, e.g. to model a page reload.
    for (const wrapper of mounted.splice(0)) if (wrapper.vm.$.isMounted && !wrapper.vm.$.isUnmounted) wrapper.unmount()
    clearToken()
    takeResumePath()
    document.body.innerHTML = ""
    sessionStorage.clear()
})
