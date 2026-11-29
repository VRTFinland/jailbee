import {mount, type VueWrapper} from "@vue/test-utils"
import {afterEach, describe, expect, it, vi} from "vitest"
import CommandQuestions from "./components/CommandQuestions.vue"
import {DASHBOARD, Dashboard} from "./dashboard"
import {PROTOCOL_VERSION, type ClientMessage, type ServerMessage} from "./protocol"
import {clearToken, getToken, setToken} from "./api"
import {DashboardSocket, type SocketHandlers} from "./socket"

class FakeWebSocket {
    static last: FakeWebSocket
    static readonly CONNECTING = 0
    static readonly OPEN = 1
    static readonly CLOSED = 3
    readyState = FakeWebSocket.CONNECTING
    sent: ClientMessage[] = []
    onopen: (() => void) | null = null
    onmessage: ((e: MessageEvent<string>) => void) | null = null
    onclose: ((e: CloseEvent) => void) | null = null
    constructor(readonly url: string) {
        FakeWebSocket.last = this
    }
    send(data: string): void {
        if (this.readyState === FakeWebSocket.CONNECTING) {
            throw new DOMException("WebSocket is still CONNECTING", "InvalidStateError")
        }
        if (this.readyState === FakeWebSocket.OPEN) this.sent.push(JSON.parse(data) as ClientMessage)
    }
    open(): void {
        this.readyState = FakeWebSocket.OPEN
        this.onopen?.()
    }
    deliver(message: ServerMessage): void {
        this.onmessage?.({data: JSON.stringify(message)} as MessageEvent<string>)
    }
    close(): void {
        this.readyState = FakeWebSocket.CLOSED
        this.onclose?.({code: 1000} as CloseEvent)
    }
}

function connect() {
    setToken("tok")
    vi.stubGlobal("WebSocket", FakeWebSocket)
    const handlers = {
        onMessage: vi.fn(),
        onUnauthorized: vi.fn(),
        onSetupMode: vi.fn(),
        onOutdated: vi.fn(),
    } satisfies SocketHandlers
    const socket = new DashboardSocket(handlers)
    socket.start()
    const close = (code: number) => FakeWebSocket.last.onclose?.({code} as CloseEvent)
    return {handlers, close, socket}
}

let questions: VueWrapper | undefined
let dashboard: Dashboard | undefined

afterEach(() => {
    questions?.unmount()
    questions = undefined
    dashboard?.stop()
    dashboard = undefined
    vi.useRealTimers()
    clearToken()
    vi.unstubAllGlobals()
    sessionStorage.clear()
})

describe("Dashboard question attention over the authenticated socket", () => {
    it("mounts while connecting and replays current attention only after each authenticated hello", async () => {
        vi.useFakeTimers()
        setToken("tok")
        vi.stubGlobal("WebSocket", FakeWebSocket)
        dashboard = new Dashboard(handlers => new DashboardSocket(handlers))
        dashboard.start()
        const first = FakeWebSocket.last
        questions = mount(CommandQuestions, {global: {provide: {[DASHBOARD]: dashboard}}})
        expect(first.sent).toEqual([])

        first.open()
        dashboard.questionAttention({interacted: false, suspended: document.hidden, on_top: true, overlay: "none"})
        expect(first.sent.map(message => message.type)).toEqual(["auth"])
        first.deliver({type: "hello", v: PROTOCOL_VERSION, device_name: "boox"})
        const initial = {type: "question_attention", v: PROTOCOL_VERSION, interacted: false, suspended: document.hidden, on_top: true, overlay: "none"}
        expect(first.sent.filter(message => message.type === "question_attention")).toEqual([initial])

        first.close()
        await vi.advanceTimersByTimeAsync(1000)
        const second = FakeWebSocket.last
        expect(second).not.toBe(first)
        dashboard.questionAttention({interacted: true, suspended: false, on_top: true, overlay: "none"})
        dashboard.questionAttention({interacted: false, suspended: true, on_top: false, overlay: "other"})
        second.open()
        expect(second.sent.map(message => message.type)).toEqual(["auth"])
        second.deliver({type: "hello", v: PROTOCOL_VERSION, device_name: "boox"})
        expect(second.sent.filter(message => message.type === "question_attention")).toEqual([
            {...initial, interacted: true, suspended: true, on_top: false, overlay: "other"},
        ])

        dashboard.questionAttention({interacted: false, suspended: false, on_top: true, overlay: "queue"})
        expect(second.sent.at(-1)).toEqual({...initial, suspended: false, overlay: "queue"})
        second.close()
        await vi.advanceTimersByTimeAsync(1000)
        const third = FakeWebSocket.last
        third.open()
        third.deliver({type: "hello", v: PROTOCOL_VERSION, device_name: "boox"})
        expect(third.sent.filter(message => message.type === "question_attention")).toEqual([
            {...initial, suspended: false, overlay: "queue"},
        ])
    })
})

describe("build updates", () => {
    it("defers a protocol mismatch until the draft clears, then tries fresh assets only once", async () => {
        const {hasUnsentWork, updateReady} = await import("./reloadDrafts")
        const reload = vi.fn()
        vi.stubGlobal("location", {...location, reload})
        hasUnsentWork.value = true
        const {handlers, close, socket} = connect()
        close(4002)
        expect(reload).not.toHaveBeenCalled()
        expect(updateReady.value).toBe(true)
        expect(sessionStorage.getItem("jailbee.protocolReload")).toBeNull()
        expect(getToken()).toBe("tok")
        expect(handlers.onUnauthorized).not.toHaveBeenCalled()
        hasUnsentWork.value = false
        expect(reload).toHaveBeenCalledTimes(1)
        expect(updateReady.value).toBe(false)
        close(4002)
        expect(reload).toHaveBeenCalledTimes(1)
        expect(handlers.onOutdated).toHaveBeenCalledTimes(1)
        socket.stop()
    })

    it("defers a mismatched build while a draft exists and preserves the reload guard", async () => {
        const {hasUnsentWork} = await import("./reloadDrafts")
        const meta = document.createElement("meta")
        meta.name = "jailbee-build"
        meta.content = "old"
        document.head.append(meta)
        hasUnsentWork.value = true
        const {handlers} = connect()
        FakeWebSocket.last.deliver({type: "hello", v: PROTOCOL_VERSION, device_name: "boox", build_id: "new"})
        expect(handlers.onOutdated).not.toHaveBeenCalled()
        expect(sessionStorage.getItem("jailbee.protocolReload")).toBeNull()
        sessionStorage.setItem("jailbee.protocolReload", String(Date.now()))
        hasUnsentWork.value = false
        expect(handlers.onOutdated).toHaveBeenCalledTimes(1)
        meta.remove()
    })
})

describe("DashboardSocket send", () => {
    it("drops a message while the socket is still connecting instead of throwing", () => {
        const {socket} = connect()
        expect(() => socket.send({type: "notification_visibility", v: PROTOCOL_VERSION, visible: true})).not.toThrow()
        FakeWebSocket.last.open()
        expect(FakeWebSocket.last.sent).toEqual([{type: "auth", v: PROTOCOL_VERSION, token: "tok"}])
    })

    it("tells the caller whether the message went out", () => {
        const {socket} = connect()
        expect(socket.send({type: "notification_visibility", v: PROTOCOL_VERSION, visible: true})).toBe(false)
        FakeWebSocket.last.open()
        expect(socket.send({type: "notification_visibility", v: PROTOCOL_VERSION, visible: true})).toBe(true)
    })
})

describe("DashboardSocket close codes", () => {
    it("4003 opens setup mode, not the outdated notice or login", () => {
        const {handlers, close} = connect()
        close(4003)
        expect(handlers.onSetupMode).toHaveBeenCalledTimes(1)
        expect(handlers.onOutdated).not.toHaveBeenCalled()
        expect(handlers.onUnauthorized).not.toHaveBeenCalled()
    })

    it("4001 clears the session and reports unauthorized only", () => {
        setToken("session")
        const {handlers, close} = connect()
        close(4001)
        expect(getToken()).toBeNull()
        expect(handlers.onUnauthorized).toHaveBeenCalledTimes(1)
        expect(handlers.onSetupMode).not.toHaveBeenCalled()
        expect(handlers.onOutdated).not.toHaveBeenCalled()
    })

    it("4002 asks the user to retry when a reload was already tried", () => {
        sessionStorage.setItem("jailbee.protocolReload", String(Date.now()))
        const {handlers, close} = connect()
        close(4002)
        expect(handlers.onOutdated).toHaveBeenCalledTimes(1)
        expect(handlers.onSetupMode).not.toHaveBeenCalled()
        expect(handlers.onUnauthorized).not.toHaveBeenCalled()
    })
})
