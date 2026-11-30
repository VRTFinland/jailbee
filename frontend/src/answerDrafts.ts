import type {Answer} from './questions'

export interface DraftSession {
  prefix: string
  agent: string
  session: string
}

export interface DraftKey extends DraftSession {
  messageId: string
}

/**
 * An answer session for one question set (one message): the answers so far and,
 * when the open question is one of this set's, its number. This is also the
 * content shared with the user's other devices (JSON).
 */
export interface AnswerDraft {
  sourceOrder?: number
  sourceText: string
  answers: Answer[]
  open?: number
}

export interface ListedAnswerDraft extends AnswerDraft {
  messageId: string
}

const namespace = 'jailbee:answer-draft:'
const completionNamespace = 'jailbee:answer-completed:'

function pruneKeys(store: Storage, matches: (key: string) => boolean, newest: string): string[] {
  const keys: string[] = []
  for (let i = 0; i < store.length; i++) {
    const key = store.key(i)
    if (key && matches(key)) keys.push(key)
  }
  const removed = keys.filter(key => key !== newest).slice(0, Math.max(0, keys.length - 100))
  for (const key of removed) store.removeItem(key)
  return removed
}

/** The key is the existing JSON-encoded session tuple, without the namespace. */
export function createCompletionHistory(storage?: Storage | null) {
  const memory = new Map<string, string[]>()
  const selections = new Map<string, string | null>()
  function getStorage(): Storage | null {
    try { return storage === undefined ? window.localStorage : storage } catch { return null }
  }
  function read(sessionKey: string): string[] {
    if (memory.has(sessionKey)) return [...memory.get(sessionKey)!]
    try {
      const value: unknown = JSON.parse(getStorage()?.getItem(completionNamespace + sessionKey) ?? '[]')
      return Array.isArray(value) ? value.filter((id): id is string => typeof id === 'string').slice(-100) : []
    } catch { return [] }
  }
  function write(sessionKey: string, ids: string[]): string[] {
    const bounded = [...new Set(ids)].slice(-100)
    memory.delete(sessionKey)
    memory.set(sessionKey, bounded)
    while (memory.size > 100) memory.delete(memory.keys().next().value!)
    try {
      const store = getStorage()
      if (store) {
        const id = completionNamespace + sessionKey
        store.removeItem(id)
        store.setItem(id, JSON.stringify(bounded))
        for (const old of pruneKeys(store, key => key.startsWith(completionNamespace) && !key.endsWith(':selected'), id)) {
          memory.delete(old.slice(completionNamespace.length))
        }
      }
    } catch { /* Keep the in-memory history. */ }
    return [...bounded]
  }
  function selection(sessionKey: string): string | null {
    if (selections.has(sessionKey)) return selections.get(sessionKey) ?? null
    try { return getStorage()?.getItem(completionNamespace + sessionKey + ':selected') || null } catch { return null }
  }
  function select(sessionKey: string, id: string | null): void {
    selections.delete(sessionKey)
    selections.set(sessionKey, id || null)
    while (selections.size > 100) selections.delete(selections.keys().next().value!)
    try {
      const store = getStorage()
      if (!store) return
      const key = completionNamespace + sessionKey + ':selected'
      store.removeItem(key)
      if (id) store.setItem(key, id)
      for (const old of pruneKeys(store, key => key.startsWith(completionNamespace) && key.endsWith(':selected'), key)) {
        selections.delete(old.slice(completionNamespace.length, -':selected'.length))
      }
    } catch { /* Keep the in-memory selection. */ }
  }
  return { read, write, selection, select }
}

function keyFor(key: DraftKey): string {
  return namespace + JSON.stringify([key.prefix, key.agent, key.session, key.messageId])
}

/** An answer draft from storage or another device; null unless it has the expected shape. */
export function parseDraft(raw: string): AnswerDraft | null {
  try {
    const value: unknown = JSON.parse(raw)
    if (!value || typeof value !== 'object') return null
    const draft = value as Record<string, unknown>
    if (typeof draft.sourceText !== 'string' || !Array.isArray(draft.answers)) return null
    if (!draft.answers.every((answer: unknown) => {
      if (!answer || typeof answer !== 'object') return false
      const item = answer as Record<string, unknown>
      return typeof item.value === 'string' && typeof item.note === 'string' && (item.other === undefined || typeof item.other === 'boolean')
    })) return null
    return {
      ...(typeof draft.sourceOrder === 'number' && Number.isSafeInteger(draft.sourceOrder) && draft.sourceOrder >= 0 ? {sourceOrder: draft.sourceOrder} : {}),
      sourceText: draft.sourceText, answers: draft.answers.map((item: Answer) => ({ value: item.value, note: item.note, ...(item.other === undefined ? {} : {other: item.other}) })),
      ...(typeof draft.open === 'number' && Number.isSafeInteger(draft.open) ? {open: draft.open} : {}),
    }
  } catch {
    return null
  }
}

export function createAnswerDraftStore(storage?: Storage | null) {
  const memory = new Map<string, string | null>()
  function getStorage(): Storage | null {
    try { return storage === undefined ? window.localStorage : storage } catch { return null }
  }
  function load(key: DraftKey): AnswerDraft | null {
    const id = keyFor(key)
    let raw: string | null
    if (memory.has(id)) raw = memory.get(id) ?? null
    else {
      try { raw = getStorage()?.getItem(id) ?? null } catch { raw = null }
    }
    return raw === null ? null : parseDraft(raw)
  }
  /**
   * Keep `draft`; `dirty` while the server has not stored it (an edit here, not
   * yet acknowledged). True when browser storage holds it, so a reload keeps it.
   */
  function save(key: DraftKey, draft: AnswerDraft, dirty = true): boolean {
    const id = keyFor(key)
    const raw = JSON.stringify({...draft, dirty})
    memory.delete(id)
    memory.set(id, raw)
    let stored = false
    try {
      const store = getStorage()
      if (store) {
        store.removeItem(id)
        store.setItem(id, raw)
        stored = true
        for (const old of pruneKeys(store, key => key.startsWith(namespace), id)) memory.delete(old)
      }
    } catch { /* Keep the in-memory draft. */ }
    while (memory.size > 100) memory.delete(memory.keys().next().value!)
    return stored
  }
  /** Whether the kept draft is an edit the server has not stored; drafts of older builds never were. */
  function dirty(key: DraftKey): boolean {
    const id = keyFor(key)
    let raw: string | null
    if (memory.has(id)) raw = memory.get(id) ?? null
    else {
      try { raw = getStorage()?.getItem(id) ?? null } catch { raw = null }
    }
    if (raw === null) return false
    try { return (JSON.parse(raw) as {dirty?: unknown}).dirty !== false } catch { return false }
  }
  function discard(key: DraftKey): void {
    const id = keyFor(key)
    memory.set(id, null)
    try { getStorage()?.removeItem(id) } catch { /* Keep the in-memory deletion. */ }
  }
  function list(session: DraftSession): ListedAnswerDraft[] {
    const keys = new Set(memory.keys())
    try {
      const store = getStorage()
      if (store) for (let i = 0; i < store.length; i++) {
        const key = store.key(i)
        if (key) keys.add(key)
      }
    } catch { /* Fall back to in-memory drafts. */ }
    const drafts: ListedAnswerDraft[] = []
    for (const id of keys) {
      if (!id.startsWith(namespace)) continue
      try {
        const parts: unknown = JSON.parse(id.slice(namespace.length))
        if (!Array.isArray(parts) || parts.length !== 4 || parts.some(part => typeof part !== 'string')) continue
        if (parts[0] !== session.prefix || parts[1] !== session.agent || parts[2] !== session.session) continue
        const messageId: string = parts[3]
        const draft = load({ ...session, messageId })
        if (draft) drafts.push({ messageId, ...draft })
      } catch { /* Ignore malformed storage keys. */ }
    }
    return drafts
  }
  return { save, load, list, discard, dirty }
}
