// Where the list view's container details go: docked on the right, docked under
// the table, or in the drawer. Pure, so the thresholds are tested exactly.

export type DetailsPaneSide = "right" | "bottom" | "auto"
export const DETAILS_PANE_SIDES: readonly DetailsPaneSide[] = ["right", "bottom", "auto"]
export const DETAILS_PANE_SIDE_LABELS: Record<DetailsPaneSide, string> = {right: "Right", bottom: "Bottom", auto: "Auto"}
export type ResolvedPaneSide = "right" | "bottom" | "drawer"

/** Below this workspace width the details always open in the drawer. */
export const DRAWER_BELOW = 600
export const MIN_PANE_WIDTH = 280
export const MAX_PANE_WIDTH = 800
/** The bottom pane's smallest height; the token --md-layout-details-min-height matches it. */
export const MIN_PANE_HEIGHT = 200

/** Lengths in CSS pixels inside the zoomed root. */
export interface PaneSpace {
    workspaceWidth: number
    workspaceHeight: number
    /** The docked table minimum: table track, both gutters, scrollbar and pane gap. */
    tableSpace: number
    /** The right pane's chosen width. */
    paneWidth: number
    /** The table's minimum height beside a bottom pane: a header and five rows. */
    tableMinHeight: number
    paneMinHeight: number
}

/** The widest right pane that leaves the docked table minimum. */
export function rightPaneLimit(space: Pick<PaneSpace, "workspaceWidth" | "tableSpace">): number {
    return Math.min(MAX_PANE_WIDTH, Math.floor(space.workspaceWidth - space.tableSpace))
}

export function resolvePaneSide(side: DetailsPaneSide, space: PaneSpace): ResolvedPaneSide {
    if (space.workspaceWidth < DRAWER_BELOW) return "drawer"
    const rightFits = rightPaneLimit(space) >= MIN_PANE_WIDTH
    const bottomFits = space.workspaceHeight >= space.tableMinHeight + space.paneMinHeight
    if (side === "right") return rightFits ? "right" : "drawer"
    if (side === "bottom") return bottomFits ? "bottom" : "drawer"
    if (space.workspaceWidth >= space.tableSpace + space.paneWidth) return "right"
    return bottomFits ? "bottom" : "drawer"
}

/** The bottom pane's height before the user drags it: 40% of the workspace. */
export function defaultPaneHeight(workspaceHeight: number): number {
    return Math.round(workspaceHeight * 0.4)
}

/** The tallest bottom pane that leaves the table its minimum, never below the pane minimum. */
export function bottomPaneLimit(
    space: Pick<PaneSpace, "workspaceHeight" | "tableMinHeight" | "paneMinHeight">,
): number {
    return Math.max(space.paneMinHeight, Math.floor(space.workspaceHeight - space.tableMinHeight))
}
