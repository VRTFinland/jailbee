import type {CardContext} from '../../protocol'

export function compactNumber(value: number): string {
    if (value < 1000) return String(value)
    const scale = value < 1000000 ? 1000 : 1000000
    return `${Number((value / scale).toFixed(value / scale < 10 ? 1 : 0))}${scale === 1000 ? 'k' : 'M'}`
}

export function contextPercent(context: CardContext): number | null {
    return context.context_window ? Math.round(context.context_tokens * 100 / context.context_window) : null
}

export function contextLabel(context: CardContext): string {
    const percent = contextPercent(context)
    return `Context ${compactNumber(context.context_tokens)}${percent === null ? '' : `, ${percent} percent`}, ${context.context_level}`
}
