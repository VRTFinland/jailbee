import type {CardContext, LoadLevel} from "../../../protocol"

/** A byte count in binary units; `?` when unknown. */
export function bytes(value: number | null | undefined): string {
    if (value == null) return "?"
    if (value < 1024) return `${value} B`
    const units = ["KiB", "MiB", "GiB", "TiB"]
    let scaled = value / 1024
    let i = 0
    while (scaled >= 1024 && i < units.length - 1) { scaled /= 1024; i++ }
    return `${Number(scaled.toFixed(1))} ${units[i]}`
}

/** A load level as a short word for the cell and as words for its name. */
export function loadWords(value: number | null | undefined, level: LoadLevel | undefined): {short: string; long: string} {
    if (value == null || !level) return {short: "Unk.", long: "load unavailable"}
    return {ok: {short: "OK", long: "normal load"}, mid: {short: "Med", long: "moderate load"}, hi: {short: "High", long: "high load"}}[level]
}

/** The unrounded context reading, without inventing a missing window. */
export function exactContext(context: CardContext): string {
    return `${context.context_tokens}${context.context_window == null ? "" : ` / ${context.context_window}`} tokens`
}

/** A name in two parts, so that a long one is cut in the middle and keeps its tail. */
export function splitName(name: string): [head: string, tail: string] {
    const characters = Array.from(name)
    return characters.length > 12 ? [characters.slice(0, -7).join(""), characters.slice(-7).join("")] : [name, ""]
}
