// The order of repositories and containers in the breadcrumb and logo menus,
// chosen by the "Menu order" setting. Every menu list is ordered here.
import type {ContainerRow, FrontPageView, RepoRow} from "../protocol"

/** Recently used (the user's own use, recorded on the host), agent activity, or name. */
export type MenuOrder = "recent" | "activity" | "name"
export const MENU_ORDERS: readonly MenuOrder[] = ["recent", "activity", "name"]
export const MENU_ORDER_LABELS: Record<MenuOrder, string> = {recent: "Recently used", activity: "Agent activity", name: "Name"}

const byName = (a: string, b: string) => a.localeCompare(b)

/** ``items`` with those ``first`` names (in that order) on top, the rest after in their own order. */
function lift<T>(items: readonly T[], first: readonly string[], key: (item: T) => string): T[] {
    const rank = new Map(first.map((name, index) => [name, index] as const))
    const at = (item: T) => rank.get(key(item)) ?? Number.POSITIVE_INFINITY
    return items.map((item, index) => ({item, index}))
        .sort((a, b) => (at(a.item) - at(b.item) || a.index - b.index))
        .map(({item}) => item)
}

/**
 * Every repository of the view, in the chosen order. Agent activity is the
 * server's order; repositories it does not name follow by name, so an empty
 * or missing order list still lists them all.
 */
export function menuRepositories(view: FrontPageView | null | undefined, order: MenuOrder): RepoRow[] {
    const named = [...view?.repos ?? []].sort((a, b) => byName(a.prefix, b.prefix))
    if (order === "name") return named
    const activity = lift(named, view?.repository_activity_order ?? [], repo => repo.prefix)
    return order === "recent" ? lift(activity, view?.recent_repositories ?? [], repo => repo.prefix) : activity
}

function activityAge(container: ContainerRow): number {
    const ages = (container.card?.sessions ?? []).flatMap(session => session.activity_age_seconds == null ? [] : [session.activity_age_seconds])
    return ages.length ? Math.min(...ages) : Number.POSITIVE_INFINITY
}

/** A repository's container cards in the chosen order; agent activity is the most recent session activity first. */
export function menuContainers(view: FrontPageView | null | undefined, repo: RepoRow, order: MenuOrder): ContainerRow[] {
    const named = [...repo.containers].sort((a, b) => byName(a.name, b.name))
    if (order === "name") return named
    const activity = named.map(row => ({row, age: activityAge(row)}))
        .sort((a, b) => a.age === b.age ? 0 : a.age - b.age)
        .map(({row}) => row)
    return order === "recent" ? lift(activity, view?.recent_containers?.[repo.prefix] ?? [], row => row.name) : activity
}

/** The other containers of the current container's repository, in the chosen order. */
export function menuSiblings(view: FrontPageView | null | undefined, repo: RepoRow, current: string | undefined, order: MenuOrder): ContainerRow[] {
    return menuContainers(view, repo, order).filter(container => container.name !== current)
}
