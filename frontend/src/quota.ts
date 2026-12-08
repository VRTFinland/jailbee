import type {QuotaRow} from './protocol'

function agentName(agent: string) { return agent === 'claude-jb' ? 'codex' : agent }

/** A recorded native profile is "claude"; every other named profile uses the proxy. */
export function sessionQuotaAgent(agent: string, profile?: string | null): string {
    return agent === 'claude' && profile && profile !== 'claude' ? 'codex' : agentName(agent)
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
