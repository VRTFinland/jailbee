import type {ContainerCardData, ContainerDetailsView} from '../protocol'

export function mergeLiveDetails(fetched: ContainerDetailsView | null, card?: ContainerCardData | null): ContainerDetailsView | null {
    if (!fetched || !card) return fetched
    const last = fetched.history.at(-1)?.at
    const newer = (card.history ?? []).filter(sample => !last || sample.at > last)
    const history = [...fetched.history, ...newer].slice(-Math.max(fetched.history.length, card.history?.length ?? 0))
    return {...fetched, card, history}
}
