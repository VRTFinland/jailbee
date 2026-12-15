import {describe, expect, it} from "vitest"
import {clampPaneHeight, defaultPaneHeight, resolvePaneSide, type PaneSpace} from "./detailsPaneSide"

// A docked table minimum of 500px: right fits from 500 + pane width; bottom from 360 + 200 = 560px tall.
const space = (over: Partial<PaneSpace> = {}): PaneSpace => ({
    workspaceWidth: 1200, workspaceHeight: 800, tableSpace: 500, paneWidth: 360,
    tableMinHeight: 360, paneMinHeight: 200, ...over,
})

describe("resolvePaneSide", () => {
    it("uses the drawer below 600px whatever the setting", () => {
        for (const side of ["right", "bottom", "auto"] as const) {
            expect(resolvePaneSide(side, space({workspaceWidth: 599, tableSpace: 0}))).toBe("drawer")
        }
        expect(resolvePaneSide("bottom", space({workspaceWidth: 600, tableSpace: 0}))).toBe("bottom")
        expect(resolvePaneSide("right", space({workspaceWidth: 600, tableSpace: 0}))).toBe("right")
    })

    it("auto picks right exactly when the table minimum plus the pane width fits", () => {
        expect(resolvePaneSide("auto", space({workspaceWidth: 860}))).toBe("right")
        expect(resolvePaneSide("auto", space({workspaceWidth: 859}))).toBe("bottom")
        expect(resolvePaneSide("auto", space({workspaceWidth: 959, paneWidth: 460}))).toBe("bottom")
        expect(resolvePaneSide("auto", space({workspaceWidth: 960, paneWidth: 460}))).toBe("right")
    })

    it("auto falls back from bottom to the drawer below the table and pane minimum height", () => {
        expect(resolvePaneSide("auto", space({workspaceWidth: 859, workspaceHeight: 560}))).toBe("bottom")
        expect(resolvePaneSide("auto", space({workspaceWidth: 859, workspaceHeight: 559}))).toBe("drawer")
        expect(resolvePaneSide("auto", space({workspaceWidth: 859, workspaceHeight: 600, tableMinHeight: 401}))).toBe("drawer")
    })

    it("an explicit right keeps clamping the pane down to its minimum before the drawer", () => {
        // 500 table + 280 minimum pane = 780: narrower than the chosen 360px pane, still docked.
        expect(resolvePaneSide("right", space({workspaceWidth: 780, workspaceHeight: 300}))).toBe("right")
        expect(resolvePaneSide("right", space({workspaceWidth: 779}))).toBe("drawer")
    })

    it("an explicit bottom that does not fit falls back to the drawer", () => {
        expect(resolvePaneSide("bottom", space({workspaceWidth: 700, workspaceHeight: 560}))).toBe("bottom")
        expect(resolvePaneSide("bottom", space({workspaceWidth: 2000, workspaceHeight: 559}))).toBe("drawer")
    })
})

describe("bottom pane height", () => {
    const fit = {workspaceHeight: 800, tableMinHeight: 360, paneMinHeight: 200}

    it("defaults to 40% of the workspace height", () => {
        expect(defaultPaneHeight(800)).toBe(320)
        expect(defaultPaneHeight(701)).toBe(280)
    })

    it("clamps between the pane minimum and the workspace less the table minimum", () => {
        expect(clampPaneHeight(300, fit)).toBe(300)
        expect(clampPaneHeight(440, fit)).toBe(440)
        expect(clampPaneHeight(441, fit)).toBe(440)
        expect(clampPaneHeight(200, fit)).toBe(200)
        expect(clampPaneHeight(199, fit)).toBe(200)
        expect(clampPaneHeight(250.6, fit)).toBe(251)
    })

    it("keeps the pane minimum when the workspace is too short for both", () => {
        expect(clampPaneHeight(300, {...fit, workspaceHeight: 500})).toBe(200)
    })
})
