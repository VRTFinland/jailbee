import {expect, it} from 'vitest'
import {isPinnedToBottom} from './pinToBottom'

const box = (scrollTop: number, clientHeight = 200, scrollHeight = 1000) => ({scrollTop, clientHeight, scrollHeight})

it('is pinned at the bottom and within a few pixels of it', () => {
    expect(isPinnedToBottom(box(800))).toBe(true)
    expect(isPinnedToBottom(box(797))).toBe(true)
})
it('is not pinned once the user scrolled up', () => {
    expect(isPinnedToBottom(box(700))).toBe(false)
    expect(isPinnedToBottom(box(0))).toBe(false)
})
it('is pinned when the output does not overflow', () => {
    expect(isPinnedToBottom(box(0, 200, 150))).toBe(true)
})
