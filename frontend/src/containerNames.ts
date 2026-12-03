import type {FrontPageView} from './protocol'

/** Resolve a container identity to its display name without changing the identity. */
export function containerName(view: FrontPageView | null | undefined, name: string): string {
    return view?.repos.flatMap(repo => repo.containers).find(row => row.name === name)?.short_name ?? name
}
