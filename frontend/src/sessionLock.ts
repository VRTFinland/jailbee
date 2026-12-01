// The session's screen lock (#206). The server enforces it: a locked session
// gets 423 from every route but lock status, unlock and log out. This store
// mirrors the server's word, so the app can show the lock screen and hide the
// dashboard. The PIN only ever travels in a request body; it is never kept.
import {reactive} from "vue"
import type {Router} from "vue-router"
import {getToken, NO_LOGIN_TOKEN, onLockedResponse, Unauthorized} from "./api"
import type {Dashboard} from "./dashboard"

export type LockState = "none" | "unlocked" | "locked"

export interface LockStatus {
    state: LockState
    idle_seconds: number | null
    /** Locked by Lock now rather than by idle time. */
    forced: boolean
    device_name: string
}

/** The idle times the server accepts, in seconds. */
export const IDLE_CHOICES = [60, 300, 600, 1800, 3600] as const
export const DEFAULT_IDLE_SECONDS = 600

export const PIN_PATTERN = /^\d{4,12}$/

/** The last allowed wrong PIN logged this device out (#206): the session is gone. */
export class LockRevoked extends Unauthorized {
    constructor() {
        super()
        this.name = "LockRevoked"
    }
}

/** The login page's `reason` after a `LockRevoked`. */
export const PIN_LOCKOUT_REASON = "pin_lockout"

export type UnlockResult =
    | {ok: true}
    | {ok: false; error: string; attemptsRemaining: number | null; retryAfter: number}

export interface LockGate {
    /** Whether the session is locked; asks the server once, then trusts the store. */
    isLocked(): Promise<boolean>
    /** Where unlocking returns to. */
    returnTo: string | null
}

async function lockRequest(path: string, init: RequestInit = {}): Promise<Response> {
    const headers = new Headers(init.headers)
    headers.set("Content-Type", "application/json")
    const token = getToken()
    if (token) headers.set("Authorization", `Bearer ${token}`)
    return fetch(path, {...init, headers})
}

function minutes(seconds: number): string {
    const m = Math.round(seconds / 60)
    return `${m} minute${m === 1 ? "" : "s"}`
}

/** "locks after 10 minutes idle" for a lock's idle time. */
export function idleLabel(seconds: number | null): string {
    return seconds === null ? "" : `${minutes(seconds)} idle`
}

export class SessionLockStore implements LockGate {
    readonly state = reactive({
        status: null as LockStatus | null,
        /** False when the server runs without login: there is nothing to lock. */
        available: true,
    })
    /** Where the tab was when the lock came; unlocking returns there. */
    returnTo: string | null = null
    private loaded: Promise<void> | null = null
    private readonly lockedListeners = new Set<() => void>()
    private readonly unlockedListeners = new Set<() => void>()

    onLocked(listener: () => void): () => void {
        this.lockedListeners.add(listener)
        return () => this.lockedListeners.delete(listener)
    }

    onUnlocked(listener: () => void): () => void {
        this.unlockedListeners.add(listener)
        return () => this.unlockedListeners.delete(listener)
    }

    /** Treat every 423 answer of `apiFetch` as the lock arriving. */
    watchResponses(): () => void {
        return onLockedResponse(() => this.markLocked())
    }

    private set(status: LockStatus | null): void {
        const was = this.state.status?.state
        this.state.status = status
        const now = status?.state
        if (now === "locked" && was !== "locked") for (const listener of [...this.lockedListeners]) listener()
        if (was === "locked" && now !== "locked") for (const listener of [...this.unlockedListeners]) listener()
    }

    /** The server said 423: the session is locked, whatever was known before. */
    markLocked(): void {
        const known = this.state.status
        this.set({
            state: "locked",
            idle_seconds: known?.idle_seconds ?? null,
            forced: known?.forced ?? false,
            device_name: known?.device_name ?? "",
        })
        // The device name and reason come with a fresh status.
        void this.refresh().catch(() => undefined)
    }

    /** Ask the server for this session's lock. Throws `Unauthorized` when the session is gone. */
    async refresh(): Promise<void> {
        if (getToken() === NO_LOGIN_TOKEN) {
            // Login is off: the server refuses every lock route, so ask nothing.
            this.state.available = false
            this.set(null)
            return
        }
        const res = await lockRequest("/api/session/lock")
        if (res.status === 401) throw new Unauthorized()
        if (res.status === 409) {
            this.state.available = false
            this.set(null)
            return
        }
        if (!res.ok) return
        const body = (await res.json()) as Partial<LockStatus>
        if (body.state !== "none" && body.state !== "unlocked" && body.state !== "locked") return
        this.state.available = true
        this.set(body as LockStatus)
    }

    async isLocked(): Promise<boolean> {
        const token = getToken()
        if (!token || token === NO_LOGIN_TOKEN) return false
        this.loaded ??= this.refresh().catch(() => undefined)
        await this.loaded
        return this.state.status?.state === "locked"
    }

    /** Turn the lock on; null on success, else the message to show. */
    async configure(pin: string, idleSeconds: number): Promise<string | null> {
        const res = await lockRequest("/api/session/lock", {
            method: "POST",
            body: JSON.stringify({pin, idle_seconds: idleSeconds}),
        }).catch(() => null)
        if (res === null) return "The server cannot be reached."
        if (res.ok) {
            this.set((await res.json()) as LockStatus)
            return null
        }
        if (res.status === 422) return "The PIN must be 4–12 digits."
        if (res.status === 409) return "This session already has a lock."
        return "The lock could not be turned on."
    }

    /** Lock at once; null on success, else the message to show. */
    async lockNow(): Promise<string | null> {
        const res = await lockRequest("/api/session/lock/now", {method: "POST"}).catch(() => null)
        if (res === null) return "The server cannot be reached."
        if (res.ok || res.status === 423) {
            if (res.ok) this.set((await res.json()) as LockStatus)
            else this.markLocked()
            return null
        }
        return "The session could not be locked."
    }

    /**
     * Tell the server a person just used the dashboard, which restarts the idle
     * time. The only call that does: nothing else the app sends counts. A 423
     * answer is the lock arriving; any other failure is ignored, the next
     * report tries again.
     */
    async reportActivity(): Promise<void> {
        const res = await lockRequest("/api/session/lock/activity", {method: "POST"}).catch(() => null)
        if (res?.status === 423) this.markLocked()
    }

    async unlock(pin: string): Promise<UnlockResult> {
        const res = await lockRequest("/api/session/lock/unlock", {
            method: "POST",
            body: JSON.stringify({pin}),
        }).catch(() => null)
        if (res === null) return {ok: false, error: "The server cannot be reached.", attemptsRemaining: null, retryAfter: 0}
        if (res.status === 401) {
            const body = (await res.json().catch(() => ({}))) as {detail?: unknown}
            throw body.detail === "lock_revoked" ? new LockRevoked() : new Unauthorized()
        }
        if (res.ok) {
            this.set((await res.json()) as LockStatus)
            return {ok: true}
        }
        // 403: a wrong PIN; 429: tried during the server's wait, the PIN unchecked.
        const body = (await res.json().catch(() => ({}))) as {attempts_remaining?: number | null; retry_after?: number}
        const attemptsRemaining = body.attempts_remaining ?? null
        const lead = res.status === 429 ? "Too many wrong PINs." : "Wrong PIN."
        const error = attemptsRemaining === null
            ? lead
            : `${lead} ${attemptsRemaining} attempt${attemptsRemaining === 1 ? "" : "s"} left before this device is logged out.`
        return {ok: false, error, attemptsRemaining, retryAfter: body.retry_after ?? 0}
    }

    /** Forget the lock (log out, log in as someone new). */
    reset(): void {
        this.loaded = null
        this.returnTo = null
        this.state.available = true
        this.state.status = null
    }
}

export const sessionLock = new SessionLockStore()
sessionLock.watchResponses()

/**
 * The app's side of the lock: when it arrives, drop every dashboard store (the
 * socket stays) and show the lock screen; after unlock, return where the tab was (the
 * dashboard refetches once a signed-in page starts it again).
 */
export function bindSessionLock(lock: SessionLockStore, dashboard: Dashboard | null, router: Router): () => void {
    const offLocked = lock.onLocked(() => {
        const current = router.currentRoute.value
        if (current.name !== "locked" && current.meta.public !== true) lock.returnTo ??= current.fullPath
        // The socket stays open: the server sends nothing while locked, and the
        // `unlocked` of another tab sharing the token arrives on it.
        dashboard?.clear()
        if (current.name !== "locked") void router.replace({name: "locked"})
    })
    const offUnlocked = lock.onUnlocked(() => {
        const target = lock.returnTo ?? "/"
        lock.returnTo = null
        if (router.currentRoute.value.name === "locked") void router.replace(target)
    })
    return () => {
        offLocked()
        offUnlocked()
    }
}
