// The one dashboard connection a tab holds while on any signed-in page: the
// front page's live state and the live transcript subscriptions. App.vue
// starts it on authenticated routes and stops it on public ones; views reach
// it with useDashboard().
import {inject, reactive, type InjectionKey} from "vue"
import {
    PROTOCOL_VERSION,
    type ChatAvailability,
    type ActionMenuItem,
    type ActionEntry,
    type ContainerDetailsView,
    type CardSettings,
    type ClientMessage,
    type FollowKey,
    type MetaMode,
    type FrontPageView,
    type RenderedEntry,
    type ServerMessage,
    type UploadSettings,
} from "./protocol"
import type {SocketHandlers} from "./socket"

export interface SocketLike {
    start(): void
    stop(): void
    send(message: ClientMessage): void
}

export type SocketFactory = (handlers: SocketHandlers) => SocketLike

export interface DashboardState {
    actionsDisabled: boolean
    actionMenus: Record<string, ActionMenuItem[]>
    actionEntries: ActionEntry[]
    actionNotice: string | null
    view: FrontPageView | null
    status: string | null
    connected: boolean
    outdated: boolean
    device: string
    uploads: UploadSettings | null
    cardSettings: CardSettings | null
    cardSettingsError: string | null
    cardSettingsPending: boolean
}

export interface FollowHandlers {
    /** New entries, in transcript order. */
    onAppend(entries: RenderedEntry[], chat?: ChatAvailability | null, agentState?: string | null): void
    /** The server refused the subscription; nothing more arrives. */
    onError?(message: string): void
}

interface Follow {
    key: FollowKey
    offset: number
    meta: MetaMode
    handlers: FollowHandlers
}

function keyId(key: FollowKey): string {
    return JSON.stringify([key.prefix, key.agent, key.session_id, key.subagent_id])
}

export class Dashboard {
    readonly state = reactive<DashboardState>({
        actionsDisabled: true,
        actionMenus: {},
        actionEntries: [],
        actionNotice: null,
        view: null,
        status: null,
        connected: false,
        outdated: false,
        device: "",
        uploads: null,
        cardSettings: null,
        cardSettingsError: null,
        cardSettingsPending: false,
    })
    private actionSerial = 0
    private readonly actionRequests = new Set<string>()
    private readonly actionRuns = new Set<number>()
    private readonly actionFinished = new Set<number>()
    private socket: SocketLike | null = null
    private readonly follows = new Map<string, Follow>()
    private settingsSerial = 0
    private pendingSettings: string | null = null
    private settingsTimeout: ReturnType<typeof setTimeout> | null = null
    private detailsSerial = 0
    private readonly details = new Map<string, (details: ContainerDetailsView | null, error?: string) => void>()
    private unauthorized: () => void = () => {}
    private setupMode: () => void = () => {}

    constructor(private readonly factory: SocketFactory) {}

    /** Where to go when the session is gone (App.vue sends the user to login). */
    onUnauthorized(handler: () => void): void {
        this.unauthorized = handler
    }

    /** Where to go when the server turns out to run setup mode (App.vue opens setup). */
    onSetupMode(handler: () => void): void {
        this.setupMode = handler
    }

    start(): void {
        if (this.socket !== null) return
        this.socket = this.factory({
            onMessage: (message) => this.handle(message),
            onConnectionChange: (connected) => {
                this.state.connected = connected
                if (!connected && this.state.cardSettingsPending) {
                    this.clearSettingsPending()
                    this.state.cardSettingsError = "Card settings could not be saved: disconnected."
                }
            },
            onUnauthorized: () => this.unauthorized(),
            onSetupMode: () => this.setupMode(),
            onOutdated: () => { this.state.outdated = true },
        })
        this.socket.start()
    }

    stop(): void {
        this.socket?.stop()
        this.socket = null
        this.state.connected = false
        this.clearSettingsPending()
    }

    /** Follow a transcript from `offset`; resubscribes after reconnects. Returns unfollow. */
    follow(key: FollowKey, offset: number, meta: MetaMode, handlers: FollowHandlers): () => void {
        const id = keyId(key)
        const entry: Follow = {key, offset, meta, handlers}
        this.follows.set(id, entry)
        if (this.state.connected) this.subscribe(entry)
        return () => {
            if (this.follows.get(id) !== entry) return
            this.follows.delete(id)
            if (this.state.connected) {
                this.socket?.send({type: "unsubscribe", v: PROTOCOL_VERSION, key})
            }
        }
    }

    runMenuItem(item_id: string): void {
        const request_id = `action-${++this.actionSerial}`
        this.actionRequests.add(request_id)
        this.socket?.send({type: "run_menu_item", v: PROTOCOL_VERSION, request_id, item_id})
    }

    /** Cancel removes the callback: late responses cannot resurrect a closed panel. */
    containerDetails(name: string, receive: (details: ContainerDetailsView | null, error?: string) => void): () => void {
        if (!this.socket || !this.state.connected) {
            receive(null, "Details unavailable while disconnected")
            return () => {}
        }
        const request_id = `details-${++this.detailsSerial}`
        const timeout = setTimeout(() => {
            const pending = this.details.get(request_id)
            this.details.delete(request_id)
            pending?.(null, "Details request timed out")
        }, 6000)
        this.details.set(request_id, (details, error) => { clearTimeout(timeout); receive(details, error) })
        this.socket.send({type: "container_details", v: PROTOCOL_VERSION, request_id, name})
        return () => { clearTimeout(timeout); this.details.delete(request_id) }
    }

    saveCardSettings(card: string[] | null, popup: string[] | null): void {
        if (!this.socket || !this.state.connected) {
            this.state.cardSettingsError = "Card settings unavailable while disconnected."
            return
        }
        this.state.cardSettingsError = null
        this.state.cardSettingsPending = true
        const request_id = `settings-${Date.now()}-${++this.settingsSerial}-${Math.random()}`
        this.pendingSettings = request_id
        this.settingsTimeout = setTimeout(() => {
            this.clearSettingsPending()
            this.state.cardSettingsError = "Card settings request timed out. Reconnect to check the saved value."
        }, 6000)
        this.socket.send({type: "set_card_settings", v: PROTOCOL_VERSION, request_id, card, popup})
    }

    private clearSettingsPending(): void {
        if (this.settingsTimeout !== null) clearTimeout(this.settingsTimeout)
        this.settingsTimeout = null
        this.pendingSettings = null
        this.state.cardSettingsPending = false
    }

    private subscribe(entry: Follow): void {
        this.socket?.send({
            type: "subscribe",
            v: PROTOCOL_VERSION,
            key: entry.key,
            offset: entry.offset,
            meta: entry.meta,
        })
    }

    private reportActionFinishes(): void {
        for (const entry of this.state.actionEntries) {
            if (entry.finished && this.actionRuns.has(entry.entry_id) && !this.actionFinished.has(entry.entry_id)) {
                this.actionFinished.add(entry.entry_id)
                this.state.actionNotice = `${entry.argv.join(" ")} ${entry.state === "done" ? "completed" : "failed"}`
            }
        }
    }

    private handle(message: ServerMessage): void {
        switch (message.type) {
            case "action_menus":
                this.state.actionsDisabled = message.disabled
                this.state.actionMenus = message.containers ?? {}
                break
            case "action_started":
                if (this.actionRequests.has(message.request_id)) {
                    this.actionRuns.add(message.entry_id)
                    this.reportActionFinishes()
                }
                break
            case "action_rejected":
                if (this.actionRequests.has(message.request_id)) this.state.actionNotice = message.reason
                break
            case "action_state":
                this.state.actionEntries = message.entries
                this.reportActionFinishes()
                break
            case "card_settings":
                this.state.cardSettings = message
                this.state.cardSettingsError = null
                if (message.request_id === this.pendingSettings) this.clearSettingsPending()
                break
            case "card_settings_error":
                this.state.cardSettingsError = message.message
                this.clearSettingsPending()
                break
            case "container_details":
            case "container_details_error": {
                const receive = this.details.get(message.request_id)
                this.details.delete(message.request_id)
                receive?.(message.type === "container_details" ? message.details : null,
                    message.type === "container_details_error" ? message.message : undefined)
                break
            }
            case "hello":
                this.state.device = message.device_name
                this.state.uploads = message.uploads ?? null
                this.socket?.send({type: "get_card_settings", v: PROTOCOL_VERSION})
                this.socket?.send({type: "get_action_menus", v: PROTOCOL_VERSION})
                for (const entry of this.follows.values()) this.subscribe(entry)
                break
            case "front_page":
                this.state.view = message.view
                this.socket?.send({type: "get_action_menus", v: PROTOCOL_VERSION})
                break
            case "status":
                this.state.status = message.message
                break
            case "append": {
                const entry = this.follows.get(keyId(message.key))
                if (entry === undefined) return
                entry.offset = message.offset
                entry.handlers.onAppend(message.entries, message.chat, message.agent_state)
                break
            }
            case "subscribe_error": {
                const id = keyId(message.key)
                const entry = this.follows.get(id)
                if (entry === undefined) return
                this.follows.delete(id)
                entry.handlers.onError?.(message.message)
                break
            }
        }
    }
}

export const DASHBOARD: InjectionKey<Dashboard> = Symbol("dashboard")

/** The app's dashboard connection; null where none is provided (isolated tests). */
export function useDashboard(): Dashboard | null {
    return inject(DASHBOARD, null)
}
