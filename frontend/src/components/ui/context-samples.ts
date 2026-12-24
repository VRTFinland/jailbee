import type {CardContext} from '../../protocol'

/** Server-judged contexts for the gallery and component tests, one per meaning. */
export const CONTEXT_SAMPLES = {
    normal: {context_tokens: 124000, context_window: 200000, context_percent: 62, context_urgency: 'normal', context_label: 'Normal', context_reason: null},
    warning: {context_tokens: 143000, context_window: 200000, context_percent: 71, context_urgency: 'warning', context_label: 'Warn', context_reason: 'reached the 70% warning limit'},
    optimize: {context_tokens: 300000, context_window: 1000000, context_percent: 30, context_urgency: 'optimize', context_label: 'Optimize', context_reason: 'reached 300k tokens; a smaller context would be faster and cheaper'},
    pressure: {context_tokens: 900000, context_window: 1000000, context_percent: 90, context_urgency: 'pressure', context_label: 'Pressure', context_reason: 'reached the 90% limit; the window is nearly full'},
    warningNoWindow: {context_tokens: 160000, context_window: null, context_percent: null, context_urgency: 'warning', context_label: 'Warn', context_reason: 'reached the 150k tokens warning limit'},
    optimizeNoWindow: {context_tokens: 320000, context_window: null, context_percent: null, context_urgency: 'optimize', context_label: 'Optimize', context_reason: 'reached 300k tokens; a smaller context would be faster and cheaper'},
} as const satisfies Record<string, CardContext>
