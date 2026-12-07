// The order of repositories and containers in the breadcrumb and logo menus.
// Every menu list is ordered here, so a different ordering (e.g. by recent use)
// replaces these functions only.
import type {ContainerRow, FrontPageView, RepoRow} from "../protocol"

/** Repositories in the server's agent-activity order (a projection of the scoped snapshot). */
export function menuRepositories(view: FrontPageView | null | undefined): RepoRow[] {
    const repos = view?.repos ?? []
    return (view?.repository_activity_order ?? repos.map(repo => repo.prefix))
        .flatMap(prefix => repos.find(repo => repo.prefix === prefix) ?? [])
}

/** A repository's container cards, the most recent session activity first. */
export function menuContainers(containers: readonly ContainerRow[]): ContainerRow[] {
    const age = (container: ContainerRow) => Math.min(...(container.card?.sessions ?? []).flatMap(session => session.activity_age_seconds == null ? [] : [session.activity_age_seconds]))
    return [...containers].sort((a, b) => age(a) - age(b))
}

/** The other containers of the current container's repository, in the repository's order. */
export function menuSiblings(containers: readonly ContainerRow[], current?: string): ContainerRow[] {
    return containers.filter(container => container.name !== current)
}
