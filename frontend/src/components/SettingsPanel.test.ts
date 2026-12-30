// The container details panel's fields: the only server-side display choice left
// after the container card's own were retired (#287).
import {flushPromises, mount} from "@vue/test-utils"
import {afterEach, expect, it, vi} from "vitest"
import {Dashboard, DASHBOARD} from "../dashboard"
import {PROTOCOL_VERSION, type CardField} from "../protocol"
import type {SocketHandlers} from "../socket"
import SettingsPanel from "./SettingsPanel.vue"

const FIELDS: CardField[] = [
    {name: "agent_timeline", label: "Agent timeline", popup_default: true},
    {name: "cpu", label: "CPU", popup_default: false},
    {name: "metadata", label: "Metadata", popup_default: true},
]

afterEach(() => { vi.unstubAllGlobals(); document.body.innerHTML = "" })

function open(popup: string[] | null) {
    let handlers!: SocketHandlers
    const send = vi.fn()
    const dashboard = new Dashboard(h => { handlers = h; return {start() {}, stop() {}, send} })
    dashboard.start()
    handlers.onConnectionChange?.(true)
    const reply = async (value: string[] | null, request_id?: string) => {
        handlers.onMessage({type: "card_settings", v: PROTOCOL_VERSION, fields: FIELDS, popup: value, request_id})
        await flushPromises()
    }
    handlers.onMessage({type: "card_settings", v: PROTOCOL_VERSION, fields: FIELDS, popup})
    const panel = mount(SettingsPanel, {global: {provide: {[DASHBOARD as symbol]: dashboard}}})
    const shown = () => FIELDS.filter(({label}) =>
        panel.get(`[aria-label="${label} in Panel"]`).attributes("aria-checked") === "true").map(({name}) => name)
    return {panel, shown, reply, disconnect: () => handlers.onConnectionChange?.(false),
        saves: () => send.mock.calls.map(([message]) => message).filter(message => message.type === "set_card_settings")}
}

it("offers panel fields only: no card switches and no sync override", () => {
    const {panel} = open(null)
    expect(panel.findAll('[role="switch"][aria-label$=" in Panel"]')).toHaveLength(FIELDS.length)
    expect(panel.find('[aria-label$=" on Card"]').exists()).toBe(false)
    expect(panel.find('[aria-label="Sync slot"]').exists()).toBe(false)
    // The device's own reader card choices are a different setting and stay.
    expect(panel.find('[aria-label="Container card in conversations"]').exists()).toBe(true)
})

it("starts from the server's defaults, then saves and resets the panel alone", async () => {
    const {panel, shown, reply, saves} = open(null)
    expect(shown()).toEqual(["agent_timeline", "metadata"])
    await panel.get('[aria-label="CPU in Panel"]').trigger("click")
    const saved = saves()[0]
    expect(saved).toEqual({type: "set_card_settings", v: PROTOCOL_VERSION, request_id: expect.any(String),
        popup: ["agent_timeline", "cpu", "metadata"]})
    await reply(saved.popup, saved.request_id)
    expect(shown()).toEqual(["agent_timeline", "cpu", "metadata"])
    await panel.get('[aria-label="Metadata in Panel"]').trigger("click")
    expect(saves()[1].popup).toEqual(["agent_timeline", "cpu"])
    await reply(["agent_timeline", "cpu"], saves()[1].request_id)
    await panel.get("button[data-reset-panel-settings]").trigger("click")
    expect(saves()[2]).toEqual({type: "set_card_settings", v: PROTOCOL_VERSION, request_id: expect.any(String), popup: null})
})

it("keeps an empty selection empty and refuses changes while disconnected", async () => {
    const {panel, shown, disconnect} = open([])
    expect(shown()).toEqual([])
    disconnect()
    await flushPromises()
    expect(panel.get('[aria-label="CPU in Panel"]').attributes("disabled")).toBeDefined()
    expect(panel.get("button[data-reset-panel-settings]").attributes("disabled")).toBeDefined()
})
