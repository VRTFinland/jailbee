// Parse retained output, not individual transport chunks: escapes and SGR state
// can cross a chunk boundary. Nothing from the command becomes HTML or CSS.
export interface OutputSpan {text: string; classes: string[]}
export interface OutputLine {spans: OutputSpan[]; kind: string}
const colors = ['black', 'red', 'green', 'yellow', 'blue', 'magenta', 'cyan', 'white']

export interface ProposalRow {title: string; state: string; detail: string}

export function proposalRows(text: string): ProposalRow[] | null {
    try {
        const value = JSON.parse(text)
        if (value.schema !== 1 || !Array.isArray(value.containers)) return null
        const rows: ProposalRow[] = []
        for (const container of value.containers) {
            if (typeof container.name !== 'string' || !Array.isArray(container.proposals)) return null
            if (!container.proposals.length) rows.push({title: container.name, state: container.available ? 'empty' : 'unavailable', detail: container.error || 'No proposals'})
            for (const proposal of container.proposals) {
                if (typeof proposal.id !== 'string' || typeof proposal.state !== 'string') return null
                const titles = Array.isArray(proposal.actions) ? proposal.actions.map((action: {title?: unknown}) => typeof action.title === 'string' ? action.title : '').filter(Boolean) : []
                rows.push({title: `${container.name} / ${proposal.id}`, state: proposal.state, detail: [proposal.error, ...titles].filter(item => typeof item === 'string').join(' · ')})
            }
            for (const store of container.stores ?? []) {
                for (const warning of [...(store.warnings ?? []), ...(store.rejected ?? [])]) {
                    if (typeof warning === 'string') rows.push({title: `${container.name} / ${store.kind}`, state: 'warning', detail: warning})
                }
            }
        }
        return rows
    } catch {return null}
}

export function outputLines(text: string, diff: boolean): OutputLine[] {
    const lines: OutputLine[] = [{spans: [], kind: ''}]
    let color = ''
    let background = ''
    let bold = false
    let index = 0
    while (index < text.length) {
        const char = text[index]
        if (char === '\x1b' || char === '\x9b' || char === '\x9d' || char === '\x90') {
            const start = char === '\x1b' ? index + 1 : index
            const code = text[start]
            if (code === '[' || char === '\x9b') {
                let end = start + 1
                while (end < text.length && !/[\x40-\x7e]/.test(text[end])) end++
                if (end === text.length) break
                const parameters = text.slice(start + 1, end)
                if (text[end] === 'm' && /^[\d;]*$/.test(parameters)) {
                    const codes = parameters.split(';').map(Number)
                    for (let i = 0; i < codes.length; i++) {
                        const value = codes[i]
                        if (value === 0) {color = ''; background = ''; bold = false}
                        else if (value === 1) bold = true
                        else if (value === 22) bold = false
                        else if (value === 39) color = ''
                        else if (value === 49) background = ''
                        else if (value >= 40 && value <= 47) background = colors[value - 40]
                        else if (value >= 100 && value <= 107) background = colors[value - 100]
                        else if (value >= 30 && value <= 37) color = colors[value - 30]
                        else if (value >= 90 && value <= 97) color = colors[value - 90]
                        // Consume extended colours as a unit; RGB numbers must not
                        // accidentally become unrelated SGR colours or emphasis.
                        else if ([38, 48, 58].includes(value)) i += codes[i + 1] === 2 ? 4 : codes[i + 1] === 5 ? 2 : codes.length
                    }
                }
                index = end + 1
            } else if (']PX^_'.includes(code) || char === '\x9d' || char === '\x90') {
                let end = start + 1
                while (end < text.length && text[end] !== '\x07' && text[end] !== '\x9c' && !(text[end] === '\x1b' && text[end + 1] === '\\')) end++
                if (end === text.length) break
                index = end + (text[end] === '\x1b' ? 2 : 1)
            } else {
                // ESC sequences may have intermediate bytes (e.g. charset selection).
                let end = start
                while (end < text.length && /[\x20-\x2f]/.test(text[end])) end++
                index = end + 1
            }
            continue
        }
        index++
        if (char === '\n') {lines.push({spans: [], kind: ''}); continue}
        if (char !== '\t' && /[\x00-\x1f\x7f-\x9f]/.test(char)) continue
        const classes = [...(color ? [`ui-output-${color}`] : []), ...(background ? [`ui-output-bg-${background}`] : []), ...(bold ? ['ui-output-bold'] : [])]
        const line = lines[lines.length - 1]
        const previous = line.spans.at(-1)
        if (previous && previous.classes.join() === classes.join()) previous.text += char
        else line.spans.push({text: char, classes})
    }
    if (diff) for (const line of lines) {
        const value = line.spans.map(span => span.text).join('')
        line.kind = value.startsWith('@@') ? 'ui-output-hunk'
            : value.startsWith('+++') || value.startsWith('---') || value.startsWith('diff ') ? 'ui-output-heading'
            : value.startsWith('+') ? 'ui-output-added' : value.startsWith('-') ? 'ui-output-removed' : ''
    }
    return lines
}
