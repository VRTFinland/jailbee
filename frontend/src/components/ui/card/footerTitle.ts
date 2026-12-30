/**
 * The footer's reserved places in order, with each one's share of the width.
 * `CardFooter` draws exactly these and `ContainerCard` lays them out from here,
 * so a new occupant takes part in the free span below without another change.
 * A small card shifts the shares a little for its numbers (`ContainerCard`);
 * which places the title may use is decided by these all the same.
 */
export const FOOTER_SLOTS = [
    {name: "pr", share: 20},
    {name: "conflict", share: 10},
    {name: "failure", share: 10},
    {name: "children", share: 32},
    {name: "inbox", share: 14},
    {name: "outbox", share: 14},
] as const
export type FooterSlot = typeof FOOTER_SLOTS[number]["name"]

/** The one-row footer as CSS grid tracks and areas. */
export const FOOTER_GRID = {
    "--footer-columns": FOOTER_SLOTS.map(slot => `minmax(0, ${slot.share}fr)`).join(" "),
    "--footer-areas": `"${FOOTER_SLOTS.map(slot => slot.name).join(" ")}"`,
}

/** A narrow card breaks the footer into two rows after this many places. */
export const FIRST_ROW = 3

export interface TitleSpan {
    first: FooterSlot
    last: FooterSlot
    /** Of the whole footer, 0 to 100. */
    share: number
}

/** The widest run of unused places next to each other, the first of equals; null below half the footer. */
export function titleSpan(occupied: ReadonlySet<FooterSlot>, slots: readonly {name: FooterSlot; share: number}[] = FOOTER_SLOTS): TitleSpan | null {
    let best = null as TitleSpan | null, run = null as TitleSpan | null
    for (const {name, share} of slots) {
        if (occupied.has(name)) { run = null; continue }
        run = {first: run?.first ?? name, last: name, share: (run?.share ?? 0) + share}
        if (run.share > (best?.share ?? 0)) best = run
    }
    return best && best.share >= 50 ? best : null
}

/** The same on a narrow card, whose title must stay in the second row unless the whole footer is free. */
export function narrowTitleSpan(occupied: ReadonlySet<FooterSlot>): TitleSpan | null {
    return occupied.size ? titleSpan(occupied, FOOTER_SLOTS.slice(FIRST_ROW)) : titleSpan(occupied)
}
