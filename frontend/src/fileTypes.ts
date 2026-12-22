export interface DirectoryEntry {
    name: string
    type: "directory" | "file" | "other"
    size: number
    mtime: number
    symlink_target: string | null
    navigable?: boolean
}

export type FileMode = "source" | "rendered" | "preview"
export type FileSession = {prefix: string; agent: string; session_id: string}

export function fileMode(value: unknown): FileMode | undefined {
    return value === "source" || value === "rendered" || value === "preview" ? value : undefined
}

export function pastedImageParts(value: unknown): RegExpExecArray | null {
    return typeof value === "string" ? /^(\d{1,15})\.(\d{1,8})\.([0-9a-f]{64})(?:\.(\d{1,8}))?$/.exec(value) : null
}

export function isHtml(path: string): boolean {
    return /\.html?$/i.test(path)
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
