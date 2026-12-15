import {mount} from "@vue/test-utils"
import {describe, expect, it} from "vitest"
import {nextTick} from "vue"
import DetailsPane from "./DetailsPane.vue"

function mountPane(side: "right" | "bottom", size: number, min = 200, max = 440) {
    const resized: number[] = []
    const wrapper = mount(DetailsPane, {
        props: {
            side, size, min, max, id: "list-details", label: "Container details",
            onResize: (value: number) => { resized.push(value); void wrapper.setProps({size: value}) },
        },
        slots: {default: "<p>details body</p>"},
        attachTo: document.body,
    })
    const pane = () => wrapper.get('aside[aria-label="Container details"]').element as HTMLElement
    const handle = () => wrapper.get('[role="separator"][aria-label="Resize container details"]')
    return {wrapper, resized, pane, handle}
}

function pointer(target: EventTarget, kind: string, at: {x?: number; y?: number}, id = 1) {
    const event = new MouseEvent(kind, {clientX: at.x ?? 0, clientY: at.y ?? 0, button: 0, bubbles: true, cancelable: true})
    Object.defineProperty(event, "pointerId", {value: id})
    target.dispatchEvent(event)
}

describe("DetailsPane", () => {
    it("renders its content with a width on the right and a height at the bottom", async () => {
        const right = mountPane("right", 360, 280, 600)
        expect(right.pane().style.width).toBe("360px")
        expect(right.pane().style.height).toBe("")
        expect(right.pane().textContent).toContain("details body")
        expect(right.handle().attributes("aria-orientation")).toBe("vertical")
        right.wrapper.unmount()
        const bottom = mountPane("bottom", 300)
        expect(bottom.pane().style.height).toBe("300px")
        expect(bottom.pane().style.width).toBe("")
        expect(bottom.handle().attributes("aria-orientation")).toBe("horizontal")
        expect(bottom.handle().attributes()).toMatchObject({"aria-valuemin": "200", "aria-valuemax": "440", "aria-valuenow": "300", "aria-valuetext": "300 pixels"})
        bottom.wrapper.unmount()
    })

    it("clamps the shown size to its range", () => {
        const tall = mountPane("bottom", 900)
        expect(tall.pane().style.height).toBe("440px")
        expect(tall.handle().attributes("aria-valuenow")).toBe("440")
        tall.wrapper.unmount()
        const short = mountPane("bottom", 150)
        expect(short.pane().style.height).toBe("200px")
        short.wrapper.unmount()
    })

    it("resizes the right pane with Left, Right, Home and End only", async () => {
        const {wrapper, resized, handle} = mountPane("right", 360, 280, 600)
        await handle().trigger("keydown", {key: "ArrowLeft"})
        await handle().trigger("keydown", {key: "ArrowRight"})
        await handle().trigger("keydown", {key: "ArrowRight"})
        await handle().trigger("keydown", {key: "ArrowUp"})
        await handle().trigger("keydown", {key: "ArrowDown"})
        await handle().trigger("keydown", {key: "End"})
        await handle().trigger("keydown", {key: "Home"})
        await handle().trigger("keydown", {key: "ArrowLeft", ctrlKey: true})
        expect(resized).toEqual([376, 360, 344, 600, 280])
        wrapper.unmount()
    })

    it("resizes the bottom pane with Up, Down, Home and End only", async () => {
        const {wrapper, resized, handle, pane} = mountPane("bottom", 300)
        await handle().trigger("keydown", {key: "ArrowUp"})
        expect(pane().style.height).toBe("316px")
        await handle().trigger("keydown", {key: "ArrowDown"})
        await handle().trigger("keydown", {key: "ArrowDown"})
        await handle().trigger("keydown", {key: "ArrowLeft"})
        await handle().trigger("keydown", {key: "ArrowRight"})
        await handle().trigger("keydown", {key: "End"})
        await handle().trigger("keydown", {key: "ArrowUp"})
        await handle().trigger("keydown", {key: "Home"})
        await handle().trigger("keydown", {key: "ArrowDown"})
        await handle().trigger("keydown", {key: "ArrowUp", altKey: true})
        expect(resized).toEqual([316, 300, 284, 440, 440, 200, 200])
        wrapper.unmount()
    })

    it("previews a bottom drag along the vertical axis and saves only on release", async () => {
        const {wrapper, resized, handle, pane} = mountPane("bottom", 300)
        pointer(handle().element, "pointerdown", {x: 50, y: 600})
        pointer(window, "pointermove", {x: 0, y: 555})
        await nextTick()
        expect(pane().style.height).toBe("345px")
        pointer(window, "pointermove", {x: 0, y: 500}, 2)
        await nextTick()
        expect(pane().style.height).toBe("345px")
        expect(resized).toEqual([])
        pointer(window, "pointerup", {x: 0, y: 400})
        await nextTick()
        expect(resized).toEqual([440])
        expect(pane().style.height).toBe("440px")
        pointer(handle().element, "pointerdown", {y: 600})
        pointer(window, "pointermove", {y: 700})
        pointer(window, "pointercancel", {y: 700})
        await nextTick()
        expect(pane().style.height).toBe("440px")
        expect(resized).toEqual([440])
        wrapper.unmount()
    })

    it("saves nothing for a press on the separator without a move", async () => {
        const {wrapper, resized, handle} = mountPane("bottom", 900)
        pointer(handle().element, "pointerdown", {y: 600})
        pointer(window, "pointerup", {y: 600})
        await nextTick()
        expect(resized).toEqual([])
        wrapper.unmount()
    })

    it("previews a right drag along the horizontal axis", async () => {
        const {wrapper, resized, handle, pane} = mountPane("right", 360, 280, 600)
        pointer(handle().element, "pointerdown", {x: 600, y: 10})
        pointer(window, "pointermove", {x: 555, y: 300})
        await nextTick()
        expect(pane().style.width).toBe("405px")
        pointer(window, "pointerup", {x: 555, y: 300})
        expect(resized).toEqual([405])
        wrapper.unmount()
    })

    it("stops a drag when the side changes", async () => {
        const {wrapper, resized, handle, pane} = mountPane("right", 360, 200, 600)
        pointer(handle().element, "pointerdown", {x: 600})
        pointer(window, "pointermove", {x: 500})
        await nextTick()
        await wrapper.setProps({side: "bottom"})
        pointer(window, "pointerup", {x: 500})
        await nextTick()
        expect(resized).toEqual([])
        expect(pane().style.height).toBe("360px")
        wrapper.unmount()
    })

    it("collapses through its own button", async () => {
        const {wrapper} = mountPane("bottom", 300)
        await wrapper.get('button[aria-label="Collapse details"]').trigger("click")
        expect(wrapper.emitted("collapse")).toHaveLength(1)
        wrapper.unmount()
    })
})
