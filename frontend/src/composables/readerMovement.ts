export type ReaderSpeed = 'off' | 'fast' | 'normal' | 'slow'

interface MovementClock {
    read: () => number
    write: (position: number) => void
    request: (callback: FrameRequestCallback) => number
    cancel: (id: number) => void
    now: () => number
}

/** A single interruptible movement; callers retain responsibility for destinations. */
export function createReaderMovement(clock: MovementClock) {
    let frame: number | undefined
    let generation = 0
    let pending: {start: number; target: number; done?: () => void} | undefined
    function cancel() {
        pending = undefined
        generation++
        if (frame !== undefined) clock.cancel(frame)
        frame = undefined
    }
    function move(target: number, height: number, speed: ReaderSpeed, reduced: boolean, done?: () => void) {
        cancel()
        const start = clock.read()
        const distance = target - start
        if (!distance) { done?.(); return }
        if (speed === 'off' || reduced || height <= 0 || Math.abs(distance) > height) {
            clock.write(target)
            done?.()
            return
        }
        pending = {start, target, done}
        const duration = {fast: 135, normal: 240, slow: 400}[speed]
        const started = clock.now()
        const current = generation
        const step = (time: number) => {
            if (generation !== current) return
            const progress = Math.min(1, Math.max(0, (time - started) / duration))
            const {start, target} = pending!
            clock.write(start + (target - start) * (1 - (1 - progress) ** 3))
            if (progress === 1) { const complete = pending?.done; frame = undefined; pending = undefined; complete?.() }
            else frame = clock.request(step)
        }
        frame = clock.request(step)
    }
    function retarget(target: number, height: number, speed: ReaderSpeed, reduced: boolean, done?: () => void) {
        if (!pending || speed === 'off' || reduced || height <= 0 || Math.abs(target - clock.read()) > height) {
            move(target, height, speed, reduced, done)
        } else {
            pending.target = target
            if (done) pending.done = done
        }
    }
    function finish() {
        const active = pending
        if (!active) return
        cancel()
        clock.write(active.target)
        active.done?.()
    }
    /** A history prepend moves the document origin without changing the route or deadline. */
    function shiftBy(distance: number) {
        if (pending) {
            pending.start += distance
            pending.target += distance
        }
    }
    return {move, retarget, cancel, finish, shiftBy, active: () => pending !== undefined}
}
