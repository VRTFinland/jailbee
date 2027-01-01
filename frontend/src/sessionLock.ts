// The session's screen lock (#206). The server enforces it: a locked session
// gets 423 from every route but lock status, unlock and log out. This store
// mirrors the server's word, so the app can show the lock screen and hide the
// dashboard. The PIN only ever travels in a request body; it is never kept.
import {reactive} from "vue"
import type {Router} from "vue-router"
import {apiHeaders, getToken, nextLockOrder, NO_LOGIN_TOKEN, onLockedResponse, Unauthorized} from "./api"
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

/** The waits before a tab at the lock screen asks for an unanswered status again. */
export const RECHECK_DELAYS_MS = [1_000, 2_000, 5_000, 10_000, 30_000, 60_000] as const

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
    return fetch(path, {...init, headers: apiHeaders(init)})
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
    /**
     * The place in the lock order (`nextLockOrder`) of the newest word the
     * status rests on. An answer to something asked before it is old (#289).
     */
    private heard = 0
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
        return onLockedResponse((asked) => this.refusedLocked(asked))
    }

    private set(status: LockStatus | null): void {
        const was = this.state.status?.state
        this.state.status = status
        const now = status?.state
        if (now !== "locked") this.stopRecheck()
        if (now === "locked" && was !== "locked") for (const listener of [...this.lockedListeners]) listener()
        if (was === "locked" && now !== "locked") for (const listener of [...this.unlockedListeners]) listener()
    }

    /**
     * Take the status an answer to a request from `asked` carries. One
     * overtaken by newer word is not applied: the server is asked again, and
     * only if it does not say does an overtaken `locked` count after all.
     */
    private async take(asked: number, status: LockStatus): Promise<void> {
        if (asked >= this.heard) {
            this.heard = asked
            this.set(status)
            return
        }
        const {heard} = this
        await this.refresh().catch(() => undefined)
        if (this.heard === heard && status.state === "locked") this.set(status)
    }

    private as(state: LockState): LockStatus {
        const known = this.state.status
        return {
            state,
            idle_seconds: known?.idle_seconds ?? null,
            forced: state === "locked" && (known?.forced ?? false),
            device_name: known?.device_name ?? "",
        }
    }

    /** A request from `asked` was answered 423. */
    private refusedLocked(asked: number): void {
        if (asked < this.heard) void this.take(asked, this.as("locked"))
        else this.markLocked()
    }

    /** The server said the session is locked, whatever was known before. */
    markLocked(): void {
        void this.take(nextLockOrder(), this.as("locked"))
        // The device name and reason come with a fresh status.
        void this.refresh().catch(() => undefined)
    }

    /** Ask the server for this session's lock. Throws `Unauthorized` when the session is gone. */
    async refresh(): Promise<void> {
        await this.ask()
    }

    /** `refresh`, telling whether the server said anything about the lock. */
    private async ask(): Promise<boolean> {
        if (getToken() === NO_LOGIN_TOKEN) {
            // Login is off: the server refuses every lock route, so ask nothing.
            this.state.available = false
            this.set(null)
            return true
        }
        const asked = nextLockOrder()
        const res = await lockRequest("/api/session/lock")
        if (res.status === 401) throw new Unauthorized()
        if (res.status === 409) {
            this.state.available = false
            this.set(null)
            return true
        }
        if (!res.ok) return false
        const body = (await res.json()) as Partial<Omit<LockStatus, "state">> & {state?: string}
        // A stale (revoked or expired) token: the server answers 200 so a
        // reload does not log a console error, but it is a 401 all the same.
        if (body.state === "signed_out") throw new Unauthorized()
        if (body.state !== "none" && body.state !== "unlocked" && body.state !== "locked") return false
        if (asked < this.heard) return true
        this.heard = asked
        this.state.available = true
        this.set(body as LockStatus)
        return true
    }

    private recheckTimer: ReturnType<typeof setTimeout> | undefined
    /** Changes whenever a recheck starts or stops, so an older one gives up. */
    private recheckRun = 0

    /**
     * Ask whether the session of this tab, at the lock screen, was unlocked
     * while nothing could tell it. The network has often just failed, so an
     * unanswered request is repeated after each of `RECHECK_DELAYS_MS`, while
     * `due()`. Anything but locked, `reset` and `stopRecheck` end it (#289).
     */
    recheck(due: () => boolean): void {
        this.stopRecheck()
        // A tab that came here before any answer counts as locked, so that an
        // unlocked one leads away like every other unlock.
        if (this.state.available) this.state.status ??= this.as("locked")
        const run = this.recheckRun
        const attempt = async (n: number): Promise<void> => {
            const settled = await this.ask().catch((e: unknown) => e instanceof Unauthorized)
            if (settled || run !== this.recheckRun || n >= RECHECK_DELAYS_MS.length) return
            this.recheckTimer = setTimeout(() => { if (due()) void attempt(n + 1) }, RECHECK_DELAYS_MS[n])
        }
        void attempt(0)
    }

    stopRecheck(): void {
        this.recheckRun++
        clearTimeout(this.recheckTimer)
    }

    /**
     * The server said the session was unlocked. It may have locked again since,
     * so its status decides, if it can be had; answers to anything asked before
     * this are old. Throws `Unauthorized` when the session is gone.
     */
    async heardUnlock(): Promise<void> {
        const heard = this.heard = nextLockOrder()
        try {
            await this.refresh()
        } catch (e) {
            if (e instanceof Unauthorized) throw e
        }
        if (this.heard === heard && this.state.status?.state === "locked") this.set(this.as("unlocked"))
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
        // The press on Lock now reported activity; let that land first, or the
        // server, already locked, answers it 423.
        await this.activityInFlight
        const asked = nextLockOrder()
        const res = await lockRequest("/api/session/lock/now", {method: "POST"}).catch(() => null)
        if (res === null) return "The server cannot be reached."
        if (res.ok || res.status === 423) {
            if (res.ok) {
                const status = (await res.json()) as LockStatus
                await this.take(asked, status)
            } else this.refusedLocked(asked)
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
        const asked = nextLockOrder()
        const sent = lockRequest("/api/session/lock/activity", {method: "POST"}).catch(() => null)
        this.activityInFlight = sent.then(() => undefined)
        const res = await sent
        if (res?.status === 423) this.refusedLocked(asked)
    }

    /** The activity report on its way, which Lock now lets land first. */
    private activityInFlight: Promise<void> = Promise.resolve()

    /**
     * A PIN-asking POST (`unlock`, `change`, `remove`). 401 is the session gone
     * (`LockRevoked` when the fifth wrong PIN did it); 403/429 are a wrong PIN or
     * a try during the server's wait. Any other refusal gets `fallback`.
     */
    private async pinCall(path: string, body: object, fallback: string): Promise<UnlockResult> {
        const asked = nextLockOrder()
        const res = await lockRequest(path, {method: "POST", body: JSON.stringify(body)}).catch(() => null)
        if (res === null) return {ok: false, error: "The server cannot be reached.", attemptsRemaining: null, retryAfter: 0}
        if (res.status === 401) {
            const answer = (await res.json().catch(() => ({}))) as {detail?: unknown}
            throw answer.detail === "lock_revoked" ? new LockRevoked() : new Unauthorized()
        }
        if (res.ok) {
            const status = (await res.json()) as LockStatus
            await this.take(asked, status)
            return {ok: true}
        }
        if (res.status !== 403 && res.status !== 429) {
            if (res.status === 423) this.refusedLocked(asked)
            return {ok: false, error: fallback, attemptsRemaining: null, retryAfter: 0}
        }
        const answer = (await res.json().catch(() => ({}))) as {attempts_remaining?: number | null; retry_after?: number}
        const attemptsRemaining = answer.attempts_remaining ?? null
        const lead = res.status === 429 ? "Too many wrong PINs." : "Wrong PIN."
        const error = attemptsRemaining === null
            ? lead
            : `${lead} ${attemptsRemaining} attempt${attemptsRemaining === 1 ? "" : "s"} left before this device is logged out.`
        return {ok: false, error, attemptsRemaining, retryAfter: answer.retry_after ?? 0}
    }

    async unlock(pin: string): Promise<UnlockResult> {
        return this.pinCall("/api/session/lock/unlock", {pin}, "The session could not be unlocked.")
    }

    /** Change the PIN, the idle time or both; the current PIN is always needed. */
    async change(currentPin: string, change: {newPin?: string; idleSeconds?: number}): Promise<UnlockResult> {
        return this.pinCall(
            "/api/session/lock/change",
            {current_pin: currentPin, new_pin: change.newPin ?? null, idle_seconds: change.idleSeconds ?? null},
            "The lock could not be changed.",
        )
    }

    /** Remove the lock with the current PIN. */
    async remove(currentPin: string): Promise<UnlockResult> {
        return this.pinCall("/api/session/lock/remove", {current_pin: currentPin}, "The lock could not be removed.")
    }

    /** Forget the lock (log out, log in as someone new). */
    reset(): void {
        this.stopRecheck()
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
