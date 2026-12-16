import {describe, expect, it} from 'vitest'
import {createReaderMovement} from './readerMovement'

describe('reader movement', () => {
    it('moves a nearby destination over virtual frames', () => {
        let y = 0
        let frame: FrameRequestCallback = () => {}
        const movement = createReaderMovement({read: () => y, write: value => { y = value }, request: cb => { frame = cb; return 1 }, cancel: () => {}, now: () => 0})
        movement.move(100, 100, 'fast', false)
        frame(60)
        expect(y).toBeGreaterThan(0)
        expect(y).toBeLessThan(100)
        frame(200)
        expect(y).toBe(100)
    })

    it('applies the threshold, overrides and cancellation in both directions', () => {
        let y = 200
        let frame: FrameRequestCallback = () => {}
        const movement = createReaderMovement({read: () => y, write: value => { y = value }, request: cb => { frame = cb; return 1 }, cancel: () => {}, now: () => 0})
        movement.move(100, 100, 'fast', false)
        frame(60)
        expect(y).toBeGreaterThan(100)
        expect(y).toBeLessThan(200)
        movement.cancel()
        const stopped = y
        frame(200)
        expect(y).toBe(stopped)
        movement.move(stopped + 101, 100, 'fast', false)
        expect(y).toBe(stopped + 101)
        movement.move(350, 100, 'off', false)
        expect(y).toBe(350)
        movement.move(300, 100, 'fast', true)
        expect(y).toBe(300)
        movement.move(250, 0, 'fast', false)
        expect(y).toBe(250)
    })

    it('finishes at the destination when motion is disabled mid-flight', () => {
        let y = 0
        let frame: FrameRequestCallback = () => {}
        const movement = createReaderMovement({read: () => y, write: value => { y = value }, request: cb => { frame = cb; return 1 }, cancel: () => {}, now: () => 0})
        movement.move(100, 100, 'fast', false)
        frame(30)
        movement.finish()
        expect(y).toBe(100)
        frame(60)
        expect(y).toBe(100)
    })

    it('retargets a burst without extending its original deadline', () => {
        let y = 0
        let now = 0
        let frame: FrameRequestCallback = () => {}
        const movement = createReaderMovement({read: () => y, write: value => { y = value }, request: cb => { frame = cb; return 1 }, cancel: () => {}, now: () => now})
        movement.move(100, 500, 'fast', false)
        now = 60
        frame(now)
        movement.retarget(150, 500, 'fast', false)
        now = 120
        frame(now)
        movement.retarget(180, 500, 'fast', false)
        frame(135)
        expect(y).toBe(180)
    })

    it('orders speeds at the same virtual instant', () => {
        const positions = (['fast', 'normal', 'slow'] as const).map(speed => {
            let y = 0
            let frame: FrameRequestCallback = () => {}
            const movement = createReaderMovement({read: () => y, write: value => { y = value }, request: cb => { frame = cb; return 1 }, cancel: () => {}, now: () => 0})
            movement.move(100, 100, speed, false)
            frame(60)
            return y
        })
        expect(positions[0]!).toBeGreaterThan(positions[1]!)
        expect(positions[1]!).toBeGreaterThan(positions[2]!)
    })
})
