import {afterEach, beforeEach, describe, expect, it, vi} from "vitest"
import {effectScope, ref} from "vue"
import {Dashboard, type SocketLike} from "../dashboard"
import {PROTOCOL_VERSION, type ClientMessage, type DraftKey, type DraftUpdate, type ServerMessage} from "../protocol"
import type {SocketHandlers} from "../socket"
import {MAX_DRAFT_CHARS} from "./draftSync"
import {DRAFT_SEND_DELAY_MS, useMessageDraft} from "./useMessageDraft"

class FakeSocket implements SocketLike {
    sent: ClientMessage[] = []
    constructor(readonly handlers: SocketHandlers) {}
    start() {}
    stop() {}
    send(message: ClientMessage) {
        this.sent.push(message)
        return true
    }
    hello() {
        this.handlers.onConnectionChange?.(true)
        this.handlers.onMessage({type: "hello", v: PROTOCOL_VERSION, device_name: "boox"})
    }
    drop() {
        this.handlers.onConnectionChange?.(false)
    }
    deliver(message: ServerMessage) {
        this.handlers.onMessage(message)
    }
}

const key: DraftKey = {prefix: "alpha", agent: "claude", session_id: "s-1", message_id: null}
const storageKey = 'jailbee:message-draft:["alpha","claude","s-1"]'

function setup({connect = true} = {}) {
    vi.stubGlobal("fetch", vi.fn(() => new Promise<Response>(() => {})))
    const sockets: FakeSocket[] = []
    const dashboard = new Dashboard(handlers => {
        const socket = new FakeSocket(handlers)
        sockets.push(socket)
        return socket
    })
    dashboard.start()
    const socket = sockets[0]
    if (connect) socket.hello()
    const draft = ref("")
    const saved = ref(false)
    const scope = effectScope()
    scope.run(() => useMessageDraft(() => key, draft, saved, dashboard))
    const updates = () => socket.sent.filter((m): m is DraftUpdate => m.type === "draft_update")
    const remote = (content: string, revision: number) => socket.deliver({type: "draft", v: PROTOCOL_VERSION, key, content, revision})
    const ack = (clientRevision: number, refused = false, revision = refused ? 0 : 100, stale = false) =>
        socket.deliver({type: "draft_ack", v: PROTOCOL_VERSION, key, client_revision: clientRevision, refused, revision, stale})
    return {dashboard, socket, draft, saved, scope, updates, remote, ack}
}

beforeEach(() => { vi.useFakeTimers() })
afterEach(() => { vi.useRealTimers() })

describe("shared message draft", () => {
    it("sends typing once it pauses, with the newest text and an increasing revision", async () => {
        const {draft, updates, scope} = setup()
        draft.value = "h"
        draft.value = "he"
        vi.advanceTimersByTime(DRAFT_SEND_DELAY_MS - 1)
        expect(updates()).toEqual([])
        draft.value = "hello"
        vi.advanceTimersByTime(DRAFT_SEND_DELAY_MS - 1)
        expect(updates()).toEqual([])
        vi.advanceTimersByTime(1)
        expect(updates().map(u => u.content)).toEqual(["hello"])
        draft.value = "hello again"
        vi.advanceTimersByTime(DRAFT_SEND_DELAY_MS)
        const [first, second] = updates()
        expect(second.client_revision).toBeGreaterThan(first.client_revision)
        expect(second.key).toEqual(key)
        scope.stop()
    })

    it("clears everywhere at once, without waiting for a pause", () => {
        const {draft, updates, scope} = setup()
        draft.value = "almost sent"
        draft.value = ""
        expect(updates().map(u => u.content)).toEqual([""])
        scope.stop()
    })

    it("fills the field with another device's draft", async () => {
        const {draft, remote, updates, scope} = setup()
        remote("from the phone", 4)
        expect(draft.value).toBe("from the phone")
        // Applying it is not an edit of this tab: nothing is sent back.
        vi.advanceTimersByTime(DRAFT_SEND_DELAY_MS)
        expect(updates()).toEqual([])
        expect(JSON.parse(localStorage.getItem(storageKey)!)).toEqual({text: "from the phone", dirty: false, base: 4})
        scope.stop()
    })

    it("keeps a newer local edit over an older remote draft until the server acknowledges it", () => {
        const {draft, saved, remote, ack, updates, scope} = setup()
        draft.value = "mine"
        vi.advanceTimersByTime(DRAFT_SEND_DELAY_MS)
        const sent = updates()[0].client_revision
        expect(saved.value).toBe(false)
        remote("theirs, written before mine reached the server", 7)
        expect(draft.value).toBe("mine")
        draft.value = "mine, longer"
        ack(sent)
        // An acknowledgement of an older write leaves the newer edit pending.
        remote("theirs again", 8)
        expect(draft.value).toBe("mine, longer")
        vi.advanceTimersByTime(DRAFT_SEND_DELAY_MS)
        ack(updates().at(-1)!.client_revision)
        expect(saved.value).toBe(true)
        remote("theirs, newer than mine", 9)
        expect(draft.value).toBe("theirs, newer than mine")
        scope.stop()
    })

    it("sends an edit made while disconnected once the connection is back", async () => {
        const {socket, draft, saved, remote, updates, scope} = setup({connect: false})
        draft.value = "typed offline"
        vi.advanceTimersByTime(DRAFT_SEND_DELAY_MS)
        expect(updates()).toEqual([])
        // Browser storage holds it, so a reload loses nothing.
        expect(saved.value).toBe(true)
        expect(JSON.parse(localStorage.getItem(storageKey)!)).toEqual({text: "typed offline", dirty: true, base: 0})
        socket.hello()
        expect(updates().map(u => u.content)).toEqual(["typed offline"])
        remote("", 0)
        expect(draft.value).toBe("typed offline")
        scope.stop()
    })

    it("restores a dirty local copy in a new tab and sends it; a synced copy yields to the server", async () => {
        localStorage.setItem(storageKey, JSON.stringify({text: "unsent before reload", dirty: true}))
        const dirty = setup()
        expect(dirty.draft.value).toBe("unsent before reload")
        expect(dirty.updates().map(u => u.content)).toEqual(["unsent before reload"])
        dirty.remote("stale server copy", 3)
        expect(dirty.draft.value).toBe("unsent before reload")
        dirty.scope.stop()
        dirty.dashboard.stop()

        localStorage.setItem(storageKey, JSON.stringify({text: "synced earlier", dirty: false}))
        const clean = setup()
        expect(clean.draft.value).toBe("synced earlier")
        expect(clean.updates()).toEqual([])
        clean.remote("", 0)
        expect(clean.draft.value).toBe("")
        expect(localStorage.getItem(storageKey)).toBeNull()
        clean.scope.stop()
    })

    it("stops waiting on a refused write: kept here as unsynced, and other devices' drafts fill the field again", () => {
        const {draft, saved, remote, ack, updates, scope} = setup()
        draft.value = "not allowed there"
        vi.advanceTimersByTime(DRAFT_SEND_DELAY_MS)
        ack(updates()[0].client_revision, true)
        expect(draft.value).toBe("not allowed there")
        expect(JSON.parse(localStorage.getItem(storageKey)!)).toEqual({text: "not allowed there", dirty: true, base: 0})
        // Browser storage holds it, so a reload loses nothing.
        expect(saved.value).toBe(true)
        remote("from the phone", 5)
        expect(draft.value).toBe("from the phone")
        scope.stop()
    })

    it("never sends a draft over the length cap, and does not wait for one", () => {
        const {draft, remote, updates, scope} = setup()
        draft.value = "x".repeat(MAX_DRAFT_CHARS + 1)
        vi.advanceTimersByTime(DRAFT_SEND_DELAY_MS)
        expect(updates()).toEqual([])
        expect(JSON.parse(localStorage.getItem(storageKey)!).dirty).toBe(true)
        remote("from the phone", 5)
        expect(draft.value).toBe("from the phone")
        scope.stop()
    })

    it("keeps a field edited here when the server drops the draft by retention", () => {
        const {draft, remote, ack, updates, scope} = setup()
        draft.value = "typed here"
        vi.advanceTimersByTime(DRAFT_SEND_DELAY_MS)
        ack(updates()[0].client_revision)
        remote("", 0)
        expect(draft.value).toBe("typed here")
        // A real clear (a revision above 0) still empties it.
        remote("", 6)
        expect(draft.value).toBe("")
        scope.stop()
    })

    it("names this tab as the writer, the same id over reloads of the tab", () => {
        const first = setup()
        first.draft.value = "typed"
        vi.advanceTimersByTime(DRAFT_SEND_DELAY_MS)
        const writer = first.updates()[0].writer
        expect(writer).toMatch(/^[0-9a-z-]{16,}$/)
        first.scope.stop()
        const again = setup()
        again.draft.value = "typed again"
        vi.advanceTimersByTime(DRAFT_SEND_DELAY_MS)
        expect(again.updates().at(-1)!.writer).toBe(writer)
        again.scope.stop()
        sessionStorage.clear()
        const otherTab = setup()
        otherTab.draft.value = "elsewhere"
        vi.advanceTimersByTime(DRAFT_SEND_DELAY_MS)
        expect(otherTab.updates().at(-1)!.writer).not.toBe(writer)
        otherTab.scope.stop()
    })

    it("resends a dirty local copy conditionally, on the server revision it was based on", () => {
        localStorage.setItem(storageKey, JSON.stringify({text: "typed offline", dirty: true, base: 5}))
        const {updates, scope} = setup()
        expect(updates().map(u => [u.content, u.base_revision])).toEqual([["typed offline", 5]])
        scope.stop()
    })

    it("bases a live edit on the last remote draft applied here, then on its own stored write", () => {
        const {draft, remote, ack, updates, scope} = setup()
        remote("from the phone", 4)
        draft.value = "from the phone, edited"
        vi.advanceTimersByTime(DRAFT_SEND_DELAY_MS)
        expect(updates().at(-1)!.base_revision).toBe(4)
        ack(updates().at(-1)!.client_revision, false, 11)
        draft.value = "edited again"
        vi.advanceTimersByTime(DRAFT_SEND_DELAY_MS)
        expect(updates().at(-1)!.base_revision).toBe(11)
        scope.stop()
    })

    it("keeps the revision of a stored earlier write with a newer unsent edit, for the resend after a reload", () => {
        const {draft, ack, updates, scope} = setup()
        draft.value = "first"
        vi.advanceTimersByTime(DRAFT_SEND_DELAY_MS)
        draft.value = "first, then more"
        ack(updates()[0].client_revision, false, 12)
        expect(JSON.parse(localStorage.getItem(storageKey)!)).toEqual({text: "first, then more", dirty: true, base: 12})
        scope.stop()
    })

    it("does not advance the base on a remote draft ignored while this tab's write is pending", () => {
        const {draft, remote, updates, scope} = setup()
        remote("from the phone", 4)
        draft.value = "mine"
        remote("from the laptop, meanwhile", 9)
        vi.advanceTimersByTime(DRAFT_SEND_DELAY_MS)
        expect(draft.value).toBe("mine")
        expect(updates().at(-1)!.base_revision).toBe(4)
        expect(JSON.parse(localStorage.getItem(storageKey)!).base).toBe(4)
        scope.stop()
    })

    it("drops a live edit the server refuses as stale: the stored draft that follows fills the field", () => {
        const {draft, saved, remote, ack, updates, scope} = setup()
        remote("from the phone", 4)
        draft.value = "mine, on an old base"
        vi.advanceTimersByTime(DRAFT_SEND_DELAY_MS)
        ack(updates().at(-1)!.client_revision, true, 0, true)
        // The edit is discarded, not kept as unsynced: a reload would not resend it.
        expect(JSON.parse(localStorage.getItem(storageKey)!).dirty).toBe(false)
        remote("from the laptop, stored first", 9)
        expect(draft.value).toBe("from the laptop, stored first")
        expect(JSON.parse(localStorage.getItem(storageKey)!)).toEqual({text: "from the laptop, stored first", dirty: false, base: 9})
        expect(saved.value).toBe(true)
        scope.stop()
    })

    it("empties the field when a stale offline copy meets a draft since cleared and pruned (revision 0)", () => {
        localStorage.setItem(storageKey, JSON.stringify({text: "typed offline, sent elsewhere since", dirty: true, base: 5}))
        const {draft, saved, remote, ack, updates, scope} = setup()
        ack(updates()[0].client_revision, true, 0, true)
        remote("", 0)
        expect(draft.value).toBe("")
        expect(localStorage.getItem(storageKey)).toBeNull()
        expect(saved.value).toBe(true)
        // Nothing to resend: no later write goes out.
        vi.advanceTimersByTime(DRAFT_SEND_DELAY_MS)
        expect(updates()).toHaveLength(1)
        scope.stop()
    })

    it("empties a field edited here when its write is stale and the server holds nothing (revision 0)", () => {
        const {draft, remote, ack, updates, scope} = setup()
        remote("from the phone", 4)
        draft.value = "mine, on a draft since sent and pruned"
        vi.advanceTimersByTime(DRAFT_SEND_DELAY_MS)
        ack(updates().at(-1)!.client_revision, true, 0, true)
        remote("", 0)
        expect(draft.value).toBe("")
        expect(localStorage.getItem(storageKey)).toBeNull()
        scope.stop()
    })

    it("counts nothing unsent after a stale ack, even when browser storage cannot keep the field", () => {
        const put = vi.spyOn(Storage.prototype, "setItem").mockImplementation(() => { throw Error("blocked") })
        try {
            const {draft, saved, ack, updates, scope} = setup()
            draft.value = "mine, on an old base"
            vi.advanceTimersByTime(DRAFT_SEND_DELAY_MS)
            expect(saved.value).toBe(false)
            ack(updates().at(-1)!.client_revision, true, 0, true)
            expect(saved.value).toBe(true)
            scope.stop()
        } finally { put.mockRestore() }
    })

    it("reads a plain-text draft an older build stored as unsynced", () => {
        localStorage.setItem(storageKey, "old format")
        const {draft, updates, scope} = setup()
        expect(draft.value).toBe("old format")
        expect(updates().map(u => u.content)).toEqual(["old format"])
        scope.stop()
    })
})


