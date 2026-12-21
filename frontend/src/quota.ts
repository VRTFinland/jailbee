import type {FrontPageView, QuotaRow} from './protocol'

function agentName(agent: string) { return agent === 'claude-jb' ? 'codex' : agent }

/** The shared snapshot owns attribution. A refresh replaces figures, not the live session key. */
export function quotaForSession(view: FrontPageView | null | undefined, prefix: string, agent: string, id: string, now: number) {
    const rows = view?.quota ?? []
    const matches = view?.repos.find(repo => repo.prefix === prefix)?.containers.flatMap(container => container.card?.sessions ?? [])
        .filter(session => session.agent === agent && session.session_id === id) ?? []
    const key = matches.length === 1 ? matches[0]?.quota_account : null
    const candidates = key ? rows.filter(row => row.agent === key[0] && row.account === key[1]
        && row.group === key[2] && row.repos.includes(prefix)) : []
    const selected = candidates.length === 1 && candidates[0]?.windows.some(window => Date.parse(window.resets_at) > now) ? candidates[0] : null
    return rows.map(row => ({...row, current: row === selected})).sort((a, b) => Number(b.current) - Number(a.current))
}

function matches(row: QuotaRow, container: string | null, agent: string | null, repoContainers: string[]): boolean {
    return (!!container && row.containers.includes(container) && (!agent || agentName(row.agent) === agentName(agent)))
        || repoContainers.some(name => row.containers.includes(name))
}

export function quotaForContext(rows: QuotaRow[], container: string | null, agent: string | null, repoContainers: string[] = []): (QuotaRow & {current: boolean})[] {
    return rows.map(row => ({...row, current: matches(row, container, agent, repoContainers)})).sort((a, b) => Number(b.current) - Number(a.current))
}

export function quotaWarning(rows: QuotaRow[], container: string | null, agent: string | null, repoContainers: string[] = []): boolean {
    return rows.some(row => matches(row, container, agent, repoContainers) && row.windows.some(window => window.used_percentage >= 90 && Date.parse(window.resets_at) > Date.now()))
}

/** The shared load level and live-window lookup for compact quota figures. */
export function quotaLevel(percent: number) { return percent >= 90 ? 'crit' : percent >= 70 ? 'warn' : 'ok' }
export function quotaWindow(row: QuotaRow | undefined, name: string, now: number) {
    return row?.windows.find(window => window.name === name && Date.parse(window.resets_at) > now)
}
