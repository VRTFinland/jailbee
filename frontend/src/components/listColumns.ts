import type {ColumnHead} from '../protocol'

// Keep the identity and the most useful live signals longest. The estimates
// include cell padding and leave room for the trailing actions column.
const priority = [
    'name', 'agent_compact', 'agent', 'state', 'cpu', 'mem_pct', 'mem_used',
    'conflict', 'pr', 'doing', 'sync', 'wt', 'outbox', 'inbox',
]
const widths: Record<string, number> = {
    name: 180, agent: 104, agent_compact: 104, cpu: 72, state: 72,
    mem_pct: 80, mem_used: 90, doing: 128, sync: 110,
}
const actionsWidth = 44

export function fitListColumns(columns: readonly ColumnHead[], width: number): ColumnHead[] {
    const widthOf = (column: ColumnHead) => widths[column.name] ?? 76
    const rank = (column: ColumnHead) => {
        const index = priority.indexOf(column.name)
        return index === -1 ? priority.length : index
    }
    let total = actionsWidth + columns.reduce((sum, column) => sum + widthOf(column), 0)
    const kept = new Set(columns)
    const candidates = columns.filter(column => column.name !== 'name').sort((a, b) => rank(b) - rank(a))
    // Leave one data column next to the name; below that minimum, scroll.
    for (const column of candidates.slice(0, -1)) {
        if (total <= width) break
        kept.delete(column)
        total -= widthOf(column)
    }
    return columns.filter(column => kept.has(column))
}
