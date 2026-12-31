import type {CardContext, ContainerCardData, LoadLevel} from "../../../protocol"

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

/** Memory for a meter, as short as it stays meaningful: 958M, 3.2G. */
export function compactBytes(value: number): string {
    const units = ["K", "M", "G", "T"]
    let scaled = value / 1024, i = 0
    while (Math.round(scaled) >= 1000 && i < units.length - 1) { scaled /= 1024; i++ }
    return `${Number(scaled.toFixed(scaled < 9.95 ? 1 : 0))}${units[i]}`
}

/** Processor cores: 1.35, 12.4, 128. Zero stays 0, a trace of use does not become it. */
export function cores(value: number): string {
    if (value > 0 && value < 0.01) return "<0.01"
    return String(Number(value.toFixed(value < 10 ? 2 : value < 100 ? 1 : 0)))
}

/** A count in a small cell. The exact figure belongs in the cell's name. */
export function capped(count: number): string {
    return count > 99 ? "99+" : String(count)
}

/** Known counts of added and removed lines, or null when the comparison is not known. */
export function changedLines(diff: string | null | undefined): {added: number; removed: number} | null {
    if (diff === "clean") return {added: 0, removed: 0}
    const match = diff?.match(/^\+(\d+)\s+-(\d+)$/)
    return match ? {added: Number(match[1]), removed: Number(match[2])} : null
}

/** Which conflicts could not be read, in words; null when nothing is missing. */
export function unknownConflicts({conflicts_known: known, warnings = []}: Pick<ContainerCardData, "conflicts_known" | "warnings">): string | null {
    const has = (kind: string) => warnings.some(entry => entry.kind === kind)
    if (known !== false || has("unresolved") && has("conflict")) return null
    return has("unresolved") ? "Whether a merge would conflict could not be read"
        : has("conflict") ? "Whether there are open conflicts could not be read" : "Merge conflicts unknown"
}

/** A load level in words. */
export function loadWords(level: LoadLevel): string {
    return {ok: "normal load", mid: "moderate load", hi: "high load"}[level]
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
