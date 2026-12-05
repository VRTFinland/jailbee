export interface DirectoryEntry {
    name: string
    type: "directory" | "file" | "other"
    size: number
    mtime: number
    symlink_target: string | null
    navigable?: boolean
}

interface Metadata {path: string; size: number; mtime: number}
export type FileEntry = Metadata & (
    | {kind: "directory"; entries: DirectoryEntry[]; total: number; truncated: boolean}
    | {kind: "text"; text: string; lines: string[]}
    | {kind: "markdown"; text: string; lines: string[]; html: string}
    | {kind: "image"}
    | {kind: "pdf"}
    | {kind: "binary"; too_large?: boolean}
)
