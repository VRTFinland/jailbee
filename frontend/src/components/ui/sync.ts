import type {CardGit} from "../../protocol"

/** The Git reading in words: its target, commit counts and diff. */
export function syncLabel({ahead, behind, diff, ref_label: ref, applicable}: CardGit): string {
    if (applicable === false) return "Git: not applicable"
    return `Git${ref ? ` ${ref}` : ""}: ahead ${ahead ?? "unavailable"}, behind ${behind ?? "unavailable"}${diff ? `, diff ${diff}` : ""}`
}
