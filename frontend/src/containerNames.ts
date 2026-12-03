import type {FrontPageView, UserNotification} from './protocol'

/** Resolve a container identity to its display name without changing the identity. */
export function containerName(view: FrontPageView | null | undefined, name: string): string {
    return view?.repos.flatMap(repo => repo.containers).find(row => row.name === name)?.short_name ?? name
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
