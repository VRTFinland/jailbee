// The card's exception row and the container view's exceptions section (#200):
// wording shared by both. Letters and TTL levels come from the server.
import type {CardExceptions, CardMount} from "../../protocol"
import {durationParts} from "./status"

/** Time left for a tooltip: "42 min left", "2h left", "2h 13m left", "1d 4h left". */
export function timeLeft(seconds: number): string {
    const {s, d, h, m} = durationParts(seconds)
    if (d) return `${d}d${h ? ` ${h}h` : ""} left`
    if (h) return `${h}h${m ? ` ${m}m` : ""} left`
    return m ? `${m} min left` : `${s}s left`
}

/** Compact time left for the card, as the terminal's LOOSE cell: 42m, 2h13m, 1d4h. */
export function compactLeft(seconds: number): string {
    const {s, d, h, m} = durationParts(seconds)
    if (d) return `${d}d${h ? `${h}h` : ""}`
    if (h) return `${h}h${m ? `${m}m` : ""}`
    return m ? `${m}m` : `${s}s`
}

export function looseLabel(exceptions: CardExceptions): string {
    return exceptions.loose_seconds_left === null ? "no expiry" : timeLeft(exceptions.loose_seconds_left)
}

/** One mount's state in words: "docs — attached, 42 min left", "ssh — off". */
export function mountLabel(mount: CardMount): string {
    if (!mount.attached) return `${mount.kind} — off`
    const left = mount.seconds_left === null ? "no expiry" : timeLeft(mount.seconds_left)
    return `${mount.kind} — attached, ${left}${mount.configured ? "" : " (not in the repo config)"}`
}

/** Whether the container deviates from its baseline: off mounts alone do not. */
export function hasExceptions(exceptions: CardExceptions | undefined): exceptions is CardExceptions {
    return !!exceptions && (exceptions.loose || exceptions.mounts.some(m => m.attached) || exceptions.egress.length > 0)
}

/** The card's exception icon: how many deviations, and each named in words. */
export function exceptionSummary(exceptions: CardExceptions): {count: number; parts: string[]} {
    const attached = exceptions.mounts.filter(m => m.attached)
    const parts = [
        ...exceptions.loose ? [`network loose, ${looseLabel(exceptions)}`] : [],
        ...attached.length ? [`mounts attached: ${attached.map(m => m.kind).join(", ")}`] : [],
        ...exceptions.egress.length ? [`extra egress: ${exceptions.egress.join(", ")}`] : [],
    ]
    return {count: (exceptions.loose ? 1 : 0) + attached.length + exceptions.egress.length, parts}
}
