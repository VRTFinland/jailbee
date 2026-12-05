/** Question label: `2` or a clarifying sub-number `2.1`. Ordering is by appearance, see compareNumbers. */
export interface Question {
  number: string
  title: string
  body: string
  titleHtml?: string
  bodyHtml?: string
  options: { letter: string; text: string; html?: string }[]
  recommendation: string | null
  start: number
  end: number
  /** Rendered header occurrence, including earlier rejected blocks with this number. */
  occurrence?: number
}

/** Numeric order of labels: 2 < 2.1 < 2.2 < 2.10 < 3. */
export function compareNumbers(a: string, b: string): number {
  const [aMajor = 0, aMinor = 0] = a.split('.').map(Number)
  const [bMajor = 0, bMinor = 0] = b.split('.').map(Number)
  return aMajor - bMajor || aMinor - bMinor
}

/** Options at most this long (characters) sit side by side in the answer panel; any longer one stacks them all. */
export const INLINE_OPTION_MAX_LENGTH = 24

export interface QuestionSet { questions: (Question & {sourceId?: string; sourceLabel?: string; reused?: boolean})[] }
export interface Answer { value: string; note: string; other?: boolean }

export function parseQuestionSet(text: string): QuestionSet | null {
  const lines = text.match(/[^\n]*(?:\n|$)/g)?.filter(Boolean) ?? []
  const questions: Question[] = []
  const occurrences = new Map<string, number>()
  let current: Question | null = null
  let offset = 0
  let fence: { char: string; length: number } | null = null
  const finishQuestion = (end: number) => {
    if (!current) return
    current.end = end
    current.body = current.body.trim()
    if (!current.recommendation || current.recommendation === 'yes' || current.options.some(o => o.letter === current!.recommendation)) questions.push(current)
    current = null
  }
  for (const raw of lines) {
    const line = raw.replace(/\r?\n$/, '')
    const marker = line.match(/^ {0,3}(`{3,}|~{3,})/)
    if (marker) {
      if (current && current.options.length === 0 && current.recommendation === null) current.body += (current.body ? '\n' : '') + line
      if (!fence) fence = { char: marker[1]![0]!, length: marker[1]!.length }
      else if (marker[1]![0] === fence.char && marker[1]!.length >= fence.length && /^ {0,3}(?:`+|~+)\s*$/.test(line)) fence = null
      offset += raw.length
      continue
    }
    if (fence) {
      if (current && current.options.length === 0 && current.recommendation === null) current.body += (current.body ? '\n' : '') + line
      offset += raw.length
      continue
    }
    if (/[\x00-\x08\x0b-\x1f\x7f]/.test(line)) return null
    if (/^\s*❓/.test(line)) {
      // Every marker ends the previous block, even when its own header is invalid.
      finishQuestion(offset)
      const markerNumber = line.match(/^[ \t]*❓ \*\*Q([1-9]\d*(?:\.[1-9]\d*)?)\*\* [-–—] /)
      const number = markerNumber?.[1] ?? ''
      const occurrence = occurrences.get(number) ?? 0
      if (markerNumber) occurrences.set(number, occurrence + 1)
      const header = line.match(/^❓ \*\*Q([1-9]\d*(?:\.[1-9]\d*)?)\*\* [-–—] \*\*(.+?)\*\*(?::\s*|\s+|$)(.*)$/)
      if (header && header[2]!.trim() && number.split('.').every(part => Number.isSafeInteger(Number(part))) && !questions.some(q => q.number === number)) {
        current = { number, title: header[2]!, body: header[3]!, options: [], recommendation: null, start: offset, end: text.length, occurrence }
      }
    } else if (current) {
      const option = line.match(/^([a-z])\)\s+(.+)$/)
      const recommendation = line.match(/^➡️\s*(.*)$/)
      if (option) {
        if (!option[2]!.trim() || current.recommendation !== null || current.options.some(o => o.letter === option[1])) current = null
        else current.options.push({ letter: option[1]!, text: option[2]! })
      } else if (/^[A-Za-z]\)/.test(line)) {
        current = null
      } else if (recommendation) {
        if (current.recommendation !== null || !recommendation[1]!.trim()) current = null
        else {
          const letter = recommendation[1]!.match(/^([a-z])(?=[:\-–—\s]|$)/)
          current.recommendation = current.options.find(o => o.letter === letter?.[1])?.letter ?? 'yes'
        }
      } else if (current.options.length === 0 && current.recommendation === null) {
        current.body += (current.body ? '\n' : '') + line
      }
    }
    offset += raw.length
  }
  finishQuestion(text.length)
  return questions.length ? { questions } : null
}

export function initialAnswers(set: QuestionSet): Answer[] {
  return set.questions.map(q => ({ value: q.recommendation ?? '', note: '' }))
}

export function buildAnswerMessage(set: QuestionSet, answers: Answer[], selected?: number[]): string {
  return set.questions.map((q, i) => {
    if (selected && !selected.includes(i)) return null
    const answer = answers[i]
    // A spaced en dash separates the note, so one inside the value becomes a hyphen.
    const value = (answer?.value ?? '').replace(/[\r\n]+/g, ' ').replaceAll(' – ', ' - ')
    const note = (answer?.note ?? '').replace(/[\r\n]+/g, ' ')
    const reused = q.reused || (q.sourceId && set.questions.some(other => other.number === q.number && other.sourceId !== q.sourceId))
    const source = reused && q.sourceLabel ? ` (${q.sourceLabel})` : ''
    return `Q${q.number}${source}: ${value}${note ? ` – ${note}` : ''}`
  }).filter((line): line is string => line !== null).join('\n')
}
