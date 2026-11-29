// Browser storage that may be missing or refuse access (private mode,
// blocked site data): every read and write is wrapped, and a failure just
// means "not remembered".

export function readItem(key: string): string | null {
    try {
        return window.localStorage.getItem(key)
    } catch {
        return null
    }
}

/** True when the value was stored. */
export function writeItem(key: string, value: string): boolean {
    try {
        window.localStorage.setItem(key, value)
        return true
    } catch {
        // not remembered
        return false
    }
}

export function removeItem(key: string): void {
    try {
        window.localStorage.removeItem(key)
    } catch {
        // nothing to forget
    }
}
