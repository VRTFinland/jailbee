const modelIdentifier = /^[A-Za-z0-9][A-Za-z0-9._:/@-]{0,127}(?:\[1m\])?$/

export function isModelIdentifier(value: string): boolean {
    // JS's $ also matches before a final line break. Require the whole token.
    return modelIdentifier.exec(value)?.[0] === value
}

type ModelCommand = {kind: 'picker'} | {kind: 'switch'; model: string} | {kind: 'invalid'}

/** Interpret only a complete outgoing turn, never a command embedded in prose. */
export function parseModelCommand(text: string): ModelCommand | null {
    const command = text.trim()
    if (command === '/model') return {kind: 'picker'}
    const target = /^\/model[ \t]+(.+)$/.exec(command)?.[1]
    if (target === undefined) return null
    return isModelIdentifier(target) ? {kind: 'switch', model: target} : {kind: 'invalid'}
}
