// Match only the trailing upload lines produced by the server.
const attachmentLine = /(?:^|\n)\[attachment: (\/tmp\/jailbee-uploads\/[^/\]\n]+\/\d+-[0-9a-f]{8}-([^/\]\n]+))\]$/

export function attachmentDisplayName(path: string): string | undefined {
    return `[attachment: ${path}]`.match(attachmentLine)?.[2]
}

export function attachmentPaths(value: string): string[] {
    const paths: string[] = []
    let match: RegExpMatchArray | null
    while ((match = value.match(attachmentLine))) {
        paths.unshift(match[1]!)
        value = value.slice(0, match.index)
    }
    return paths
}

export function splitAttachments(value: string): {text: string; names: string[]} {
    const names: string[] = []
    let match: RegExpMatchArray | null
    while ((match = value.match(attachmentLine))) {
        names.unshift(match[2]!)
        value = value.slice(0, match.index)
    }
    return {text: value, names}
}
