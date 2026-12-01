import {mount, type VueWrapper} from "@vue/test-utils"
import {afterEach, describe, expect, it, vi} from "vitest"
import MetricPopover from "./MetricPopover.vue"
import type {HistorySample} from "../../protocol"

const history: HistorySample[] = [
    {at: "2026-12-01T10:00:00Z", cpu_percent: 10, memory_bytes: 1048576 * 100},
    {at: "2026-12-01T10:00:30Z", cpu_percent: 40, memory_bytes: 1048576 * 200},
]
const mounted: VueWrapper[] = []
function render(metric: "cpu" | "memory" = "cpu") {
    const wrapper = mount(MetricPopover, {attachTo: document.body, props: {metric, history, percent: 40, usedBytes: 1048576 * 200, limitBytes: 1048576 * 1024, limitCores: 2},
        slots: {default: "<span data-testid=figure>40%</span>"}})
    mounted.push(wrapper)
    return wrapper
}
afterEach(() => { mounted.splice(0).forEach(w => w.unmount()); vi.useRealTimers(); document.body.innerHTML = "" })

describe("MetricPopover", () => {
    it("is closed until the figure is hovered, then shows only that metric", async () => {
        vi.useFakeTimers()
        const wrapper = render("cpu")
        expect(document.querySelector("[data-metric-popover]")).toBeNull()
        await wrapper.get("[data-metric-trigger]").trigger("pointerenter", {pointerType: "mouse"})
        vi.advanceTimersByTime(400)
        await wrapper.vm.$nextTick()
        const pop = document.querySelector("[data-metric-popover]")!
        expect(pop.getAttribute("data-metric-popover")).toBe("cpu")
        expect(pop.textContent).toContain("CPU")
        expect(pop.textContent).not.toContain("MEM")
        expect(pop.querySelectorAll("figure")).toHaveLength(1)
        await wrapper.get("[data-metric-trigger]").trigger("pointerleave", {pointerType: "mouse"})
        vi.advanceTimersByTime(400)
        await wrapper.vm.$nextTick()
        expect(document.querySelector("[data-metric-popover]")).toBeNull()
    })
    it("opens on keyboard focus and closes on blur and Escape", async () => {
        const wrapper = render("memory")
        const trigger = wrapper.get("[data-metric-trigger]")
        expect(trigger.attributes("tabindex")).toBe("0")
        await trigger.trigger("focus")
        expect(document.querySelector("[data-metric-popover]")!.textContent).toContain("MEM")
        await trigger.trigger("keydown", {key: "Escape"})
        expect(document.querySelector("[data-metric-popover]")).toBeNull()
        await trigger.trigger("focus")
        await trigger.trigger("blur")
        expect(document.querySelector("[data-metric-popover]")).toBeNull()
    })
    it("does not open on the focus a mouse press causes, so the popover cannot swallow the click", async () => {
        const wrapper = render("memory")
        const trigger = wrapper.get("[data-metric-trigger]")
        await trigger.trigger("pointerdown", {pointerType: "mouse"})
        await trigger.trigger("focus")
        expect(document.querySelector("[data-metric-popover]")).toBeNull()
        await trigger.trigger("pointerup", {pointerType: "mouse"})
        await trigger.trigger("blur")
        await trigger.trigger("focus")
        expect(document.querySelector("[data-metric-popover]")).not.toBeNull()
        wrapper.unmount()
    })
    it("does not open on the focus a short touch tap causes", async () => {
        const wrapper = render("memory")
        const trigger = wrapper.get("[data-metric-trigger]")
        await trigger.trigger("pointerdown", {pointerType: "touch", button: 0})
        await trigger.trigger("focus")
        expect(document.querySelector("[data-metric-popover]")).toBeNull()
    })
    it("opens on a long touch press and not on a short one", async () => {
        vi.useFakeTimers()
        const wrapper = render("cpu")
        const trigger = wrapper.get("[data-metric-trigger]")
        await trigger.trigger("pointerdown", {pointerType: "touch", button: 0})
        vi.advanceTimersByTime(200)
        await trigger.trigger("pointerup", {pointerType: "touch"})
        vi.advanceTimersByTime(600)
        await wrapper.vm.$nextTick()
        expect(document.querySelector("[data-metric-popover]")).toBeNull()
        await trigger.trigger("pointerdown", {pointerType: "touch", button: 0})
        vi.advanceTimersByTime(600)
        await wrapper.vm.$nextTick()
        expect(document.querySelector("[data-metric-popover]")).not.toBeNull()
    })
    it("swallows the click that follows the release of a long press, once, before any ancestor sees it", async () => {
        vi.useFakeTimers()
        const wrapper = render("cpu")
        const trigger = wrapper.get("[data-metric-trigger]")
        const seen = vi.fn()
        document.body.addEventListener("click", seen, true)
        await trigger.trigger("pointerdown", {pointerType: "touch", button: 0})
        vi.advanceTimersByTime(600)
        await trigger.trigger("pointerup", {pointerType: "touch"})
        await trigger.trigger("click")
        expect(seen).not.toHaveBeenCalled()
        expect(document.querySelector("[data-metric-popover]")).not.toBeNull()
        await trigger.trigger("click")
        expect(seen).toHaveBeenCalledTimes(1)
        document.body.removeEventListener("click", seen, true)
    })
    it("does not swallow a click when the press was short", async () => {
        vi.useFakeTimers()
        const wrapper = render("cpu")
        const trigger = wrapper.get("[data-metric-trigger]")
        const seen = vi.fn()
        document.body.addEventListener("click", seen, true)
        await trigger.trigger("pointerdown", {pointerType: "touch", button: 0})
        vi.advanceTimersByTime(100)
        await trigger.trigger("pointerup", {pointerType: "touch"})
        await trigger.trigger("click")
        expect(seen).toHaveBeenCalledTimes(1)
        document.body.removeEventListener("click", seen, true)
    })
    it("stops swallowing after a while if no click arrives", async () => {
        vi.useFakeTimers()
        const wrapper = render("cpu")
        const trigger = wrapper.get("[data-metric-trigger]")
        const seen = vi.fn()
        document.body.addEventListener("click", seen, true)
        await trigger.trigger("pointerdown", {pointerType: "touch", button: 0})
        vi.advanceTimersByTime(600)
        vi.advanceTimersByTime(1000)
        await trigger.trigger("click")
        expect(seen).toHaveBeenCalledTimes(1)
        document.body.removeEventListener("click", seen, true)
    })
    it("uses the memory samples in MiB for memory", async () => {
        const wrapper = render("memory")
        await wrapper.get("[data-metric-trigger]").trigger("focus")
        expect(document.querySelector("[data-metric-popover]")!.textContent).toContain("200 MiB")
    })
})
