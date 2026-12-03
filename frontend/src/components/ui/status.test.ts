import {describe, expect, it, vi} from "vitest"
import {mount} from "@vue/test-utils"
import StatusChip, {STATUS_NAMES} from "./StatusChip.vue"
import {agentStatus, containerStatus, rowStatuses, sessionStatus} from "./status"
import vocabulary from "./status-vocabulary.json"

// The wire values come from the dashboard core (tests/test_web_status_vocabulary.py
// keeps the JSON equal to STATE_SORT_RANK, ROW_PHASE_STYLES and URGENCY), so a
// new core value fails here, not in a browser.

describe("status mapping", () => {
    it.each(vocabulary.states)("maps the container state %s to a known chip", (state) => {
        const status = containerStatus({state, phase: null})
        expect(status.status).not.toBe("unknown")
        expect(status.label).toBe(state.toLowerCase())
    })

    it.each(vocabulary.phases)("maps the row phase %s to a known chip over the state", (phase) => {
        expect(containerStatus({state: "Running", phase})).toEqual({status: phase, label: phase})
    })

    it.each(vocabulary.agents)("maps the agent state %s to a known chip", (family) => {
        const state = family === "error" ? "error:rate_limit" : family
        const status = agentStatus(state)
        expect(status?.status).toBe(family)
    })

    it.each([
        ["waiting", "waiting for you"], ["busy", "working"], ["idle", "idle"], ["shell", "shell"],
        ["error:overloaded", "API error: overloaded"],
    ])("words the agent state %s as %s", (state, label) => {
        expect(agentStatus(state)?.label).toBe(label)
    })

    it("has no agent chip without an agent", () => {
        expect(agentStatus(null)).toBeNull()
    })

    it.each([
        [{state: "Error", phase: null}, "Error"],
        [{state: "Running", phase: "migrating"}, "migrating"],
    ])("keeps an unknown container value as neutral raw text: %o", (row, label) => {
        expect(containerStatus(row)).toEqual({status: "unknown", label})
    })

    it("keeps an unknown agent state as neutral raw text", () => {
        expect(agentStatus("compacting")).toEqual({status: "unknown", label: "compacting"})
    })

    it("gives a row its container chip, then its agent chip", () => {
        expect(rowStatuses({state: "Stopped", phase: null, agent: null})).toEqual([
            {status: "stopped", label: "stopped"},
        ])
        expect(rowStatuses({state: "Running", phase: "booting", agent: "error:auth"})).toEqual([
            {status: "booting", label: "booting"},
            {status: "error", label: "API error: auth"},
        ])
    })

    it("renders every wire value as a chip with an icon beside its words", () => {
        const rows = [
            ...vocabulary.states.map((state) => ({state, phase: null, agent: null})),
            ...vocabulary.phases.map((phase) => ({state: "Running", phase, agent: null})),
            ...vocabulary.agents.map((agent) => ({
                state: "Running", phase: null, agent: agent === "error" ? "error:quota" : agent,
            })),
        ]
        for (const row of rows) {
            for (const status of rowStatuses(row)) {
                const chip = mount(StatusChip, {props: status})
                expect(chip.find("svg").exists()).toBe(true)
                expect(chip.text()).toBe(status.label)
            }
        }
    })
})

describe("session status policy", () => {
    it("marks live sessions and leaves earlier sessions unmarked", () => {
        expect(sessionStatus({live: true})).toEqual({status: "running", label: "live"})
        expect(sessionStatus({live: false})).toBeNull()
    })
})

describe("icon-only statuses", () => {
    it("shows a tooltip on touch long-press without activating the lifecycle action", async () => {
        vi.useFakeTimers()
        const click = vi.fn()
        const chip = mount(StatusChip, {attachTo: document.body, props: {status: "stopped", action: true, iconOnly: true, onClick: click}})
        await chip.trigger("pointerdown", {pointerType: "touch"})
        await vi.advanceTimersByTimeAsync(500)
        expect(document.body.querySelector('[role="tooltip"]')?.textContent).toBe("stopped")
        expect(chip.find('[role="tooltip"]').exists()).toBe(false)
        await chip.trigger("pointerup", {pointerType: "touch"})
        await chip.trigger("click")
        expect(click).not.toHaveBeenCalled()
        await chip.trigger("click")
        expect(click).toHaveBeenCalledOnce()
        chip.unmount()
        vi.useRealTimers()
    })
    it("distinguishes every state by its e-ink symbol", () => {
        const paths = STATUS_NAMES.map(status => mount(StatusChip, {props: {status, iconOnly: true}})
            .get('.status-icon-eink path').attributes('d'))
        expect(new Set(paths).size).toBe(STATUS_NAMES.length)
    })
    it("keeps unknown states accessible without visible words", () => {
        const chip = mount(StatusChip, {props: {status: "unknown", label: "mystery", iconOnly: true}})
        expect(chip.attributes("aria-label")).toBe("mystery")
        expect(chip.attributes("title")).toBe("mystery")
        expect(chip.text()).toBe("")
        expect(chip.find("svg").exists()).toBe(true)
    })
})

describe("StatusChip fallback", () => {
    it("renders an unknown status as a neutral chip with the raw text instead of throwing", () => {
        const chip = mount(StatusChip, {props: {status: "unknown", label: "Error"}})
        expect(chip.attributes("data-status")).toBe("unknown")
        expect(chip.text()).toBe("Error")
        expect(chip.find("svg").exists()).toBe(false)
    })

    it("treats an unmapped status that slipped through as unknown", () => {
        const chip = mount(StatusChip, {props: {status: "Frozen" as never}})
        expect(chip.attributes("data-status")).toBe("unknown")
        expect(chip.text()).toBe("Frozen")
    })
})

describe("StatusChip action variant", () => {
    it("is a button that keeps the status words and icon", () => {
        const chip = mount(StatusChip, {props: {status: "stopped", action: true}})
        expect(chip.element.tagName).toBe("BUTTON")
        expect(chip.attributes("type")).toBe("button")
        expect(chip.attributes("data-status")).toBe("stopped")
        expect(chip.text()).toBe("stopped")
        expect(chip.find("svg").exists()).toBe(true)
    })

    it("is named by its words, not an image role, when icon-only", () => {
        const chip = mount(StatusChip, {props: {status: "running", action: true, iconOnly: true}})
        expect(chip.attributes("role")).toBeUndefined()
        expect(chip.attributes("aria-label")).toBe("running")
    })

    it("stays a span without it", () => {
        expect(mount(StatusChip, {props: {status: "stopped"}}).element.tagName).toBe("SPAN")
    })
})

describe("StatusChip plain pill", () => {
    it("shows words only, neutral (no status styling), and takes slot content as its words", () => {
        const chip = mount(StatusChip, {props: {status: "running", plain: true}, slots: {default: "<b>running</b> · 3 h"}})
        expect(chip.find("svg").exists()).toBe(false)
        expect(chip.attributes("data-status")).toBeUndefined()
        expect(chip.attributes("data-plain")).toBe("true")
        expect(chip.text()).toBe("running · 3 h")
    })
})
