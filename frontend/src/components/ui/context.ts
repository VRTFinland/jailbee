import type {CardContext} from '../../protocol'

export function compactNumber(value: number): string {
    if (value < 1000) return String(value)
    const scale = value < 1000000 ? 1000 : 1000000
    return `${Number((value / scale).toFixed(value / scale < 10 ? 1 : 0))}${scale === 1000 ? 'k' : 'M'}`
}

/** A context size, rounded down so that it never claims a limit early. */
export function contextSize(tokens: number): string {
    const unit = tokens < 1000 ? 1 : (tokens < 1000000 ? 1000 : 1000000) / (tokens < (tokens < 1000000 ? 10000 : 10000000) ? 10 : 1)
    return compactNumber(Math.floor(tokens / unit) * unit)
}

/** The accessible sentence: usage, the known percentage, the urgency's word and its reason. */
export function contextLabel(context: CardContext): string {
    const percent = context.context_percent === null ? '' : `, ${context.context_percent} percent`
    return `Context ${contextSize(context.context_tokens)}${percent}, ${contextUrgencyText(context)}`
}

export function contextUrgencyText(context: CardContext): string {
    return context.context_reason ? `${context.context_label}: ${context.context_reason}` : context.context_label
}
