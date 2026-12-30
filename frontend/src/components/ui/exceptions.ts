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

/** The largest whole unit of the time left, for a narrow cell: 9m, 2h, 1d. */
export function shortLeft(seconds: number): string {
    const {s, d, h, m} = durationParts(seconds)
    return d ? `${d}d` : h ? `${h}h` : m || !s ? `${m}m` : `${s}s`
}

export function looseLabel(exceptions: CardExceptions): string {
    if (exceptions.loose_expiry_known === false) return "time left unknown"
    return exceptions.loose_seconds_left === null ? "no expiry" : timeLeft(exceptions.loose_seconds_left)
}

/** A loose network's time left beside its globe. */
export function looseTime(exceptions: CardExceptions): string {
    if (exceptions.loose_expiry_known === false) return "?"
    return exceptions.loose_seconds_left === null ? "∞" : compactLeft(exceptions.loose_seconds_left)
}

type MountFacts = Pick<CardMount, "attached" | "seconds_left"> & Partial<CardMount>

/** What a mount's state is, in words: access and time left, never claimed live for a stopped container. */
export function mountState(mount: MountFacts, {access, permanent}: {access?: CardExceptions["mounts_access"]; permanent?: boolean} = {}): string {
    const foreign = mount.configured === false ? "not in the repository configuration"
        : mount.configured === null ? "repository configuration unreadable" : ""
    if (!mount.attached) return ["off", foreign].filter(Boolean).join(", ")
    const mode = mount.mode === "ro" ? "read-only" : mount.mode === "rw" ? "read-write" : "access mode unknown"
    const left = permanent ? "" : mount.expiry_known === false ? "time left unknown"
        : mount.seconds_left === null ? "no expiry" : mount.seconds_left <= 0 ? "time is up" : timeLeft(mount.seconds_left)
    const held = access === "configured" ? "when the container runs" : ""
    return [permanent ? "always attached" : "attached", held, mode, left, foreign].filter(Boolean).join(", ")
}

/** One mount's state in words: "docs — attached, read-only, 42 min left", "ssh — off". */
export function mountLabel(mount: CardMount, exceptions?: CardExceptions): string {
    if (exceptions?.mounts_known === false) return `${mount.kind} — state unknown`
    return `${mount.kind} — ${mountState(mount, {access: exceptions?.mounts_access})}`
}

/** What stands under a mount's letter: its time left, nothing when off. */
export function mountTime(mount: CardMount, known = true): string {
    if (!known) return "?"
    if (!mount.attached) return ""
    return mount.expiry_known === false ? "?" : mount.seconds_left === null ? "∞" : shortLeft(mount.seconds_left)
}

/** Letters that fit a card's mount cell beside the count of the rest. */
const MOUNT_PLACES = 4
/** The first kinds in the server's order. What does not fit is counted, attached kinds separately, and never moves a letter. */
export function mountRow(mounts: readonly CardMount[]): {shown: CardMount[]; hidden: number; hiddenAttached: number} {
    if (mounts.length <= MOUNT_PLACES) return {shown: [...mounts], hidden: 0, hiddenAttached: 0}
    const rest = mounts.slice(MOUNT_PLACES - 1)
    return {shown: mounts.slice(0, MOUNT_PLACES - 1), hidden: rest.length, hiddenAttached: rest.filter(mount => mount.attached).length}
}
