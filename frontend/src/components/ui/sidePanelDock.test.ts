import {describe, expect, it} from "vitest"
import {dockSidePanel} from "./sidePanelDock"

describe("dockSidePanel", () => {
    it("keeps the page docked while any panel is, and undocks each panel once", () => {
        const root = document.createElement("div")
        const first = dockSidePanel(root)
        const second = dockSidePanel(root)
        first()
        first()
        expect(root.hasAttribute("data-side-panel")).toBe(true)
        second()
        expect(root.hasAttribute("data-side-panel")).toBe(false)
    })
})
