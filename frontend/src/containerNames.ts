import type {FrontPageView, UserNotification} from './protocol'

/** Resolve a container identity to its display name without changing the identity. */
export function containerName(view: Pick<FrontPageView, 'repos'> | null | undefined, name: string, crossRepository = false): string {
    const repo = view?.repos.find(repo => repo.containers.some(row => row.name === name))
    const row = repo?.containers.find(row => row.name === name)
    if (!row || !repo) return name
    const ambiguous = crossRepository && view?.repos.some(other => other.prefix !== repo.prefix && other.containers.some(candidate => candidate.short_name === row.short_name))
    return ambiguous ? `${repo.prefix}/${row.short_name}` : row.short_name
}

/** Display standalone identity tokens in prose, never substrings or paths. */
export function displayContainerText(text: string, names: ReadonlyMap<string, string>): string {
    return text.replace(/[\p{L}\p{N}_./\\:@%+~-]+/gu, token => {
        const word = token.replace(/[.:]+$/, '')
        return (names.get(word) ?? word) + token.slice(word.length)
    })
}

export function displayNotification(notice: UserNotification, display: (name: string) => string): UserNotification {
    const names = new Map([[notice.container, display(notice.container)]])
    return {...notice, title: displayContainerText(notice.title, names),
        body: notice.body === null ? null : displayContainerText(notice.body, names)}
}
