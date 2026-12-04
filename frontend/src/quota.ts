import type {QuotaRow} from './protocol'

function agentName(agent: string) { return agent === 'claude-jb' ? 'codex' : agent }

/** A recorded native profile is "claude"; every other named profile uses the proxy. */
export function sessionQuotaAgent(agent: string, profile?: string | null): string {
    return agent === 'claude' && profile && profile !== 'claude' ? 'codex' : agentName(agent)
}

export function quotaForContext(rows: QuotaRow[], container: string | null, agent: string | null, repoContainers?: string[]): QuotaRow[] {
    if (!container) return rows.filter(row => repoContainers ? row.containers.some(name => repoContainers.includes(name)) : row.containers.length > 0).slice(0, 3)
    return rows.filter(row => row.containers.includes(container) && (!agent || agentName(row.agent) === agentName(agent)))
}

export function quotaWarning(rows: QuotaRow[], container: string | null, agent: string | null): boolean {
    return !!container && quotaForContext(rows, container, agent).some(row => row.windows.some(window => window.used_percentage >= 90 && Date.parse(window.resets_at) > Date.now()))
}
