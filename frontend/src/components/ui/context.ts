import type {CardContext} from '../../protocol'

const UNITS = ['', 'k', 'M', 'G', 'T']
/** At most three significant characters and a unit: 999, 1.2k, 125k, 9.5M. Beyond 999T a power of ten: 1e119. */
export function compactNumber(value: number): string {
    let scaled = value, unit = 0
    // Compare the rounded figure, or 999 999 would read 1000k.
    while (Math.round(scaled) >= 1000 && unit < UNITS.length - 1) { scaled /= 1000; unit++ }
    if (Math.round(scaled) >= 1000) return value.toExponential(0).replace('+', '')
    return `${unit ? Number(scaled.toFixed(scaled < 9.95 ? 1 : 0)) : value}${UNITS[unit]}`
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
