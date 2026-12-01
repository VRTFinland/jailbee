import {readFileSync} from 'node:fs'
import {describe, expect, it, vi} from 'vitest'

const source = readFileSync('public/notification-worker.js', 'utf8')

function worker() {
    const handlers = new Map<string, (event: unknown) => void>()
    const matching = {close: vi.fn(), tag: 'waiting:s'}
    const unrelated = {close: vi.fn(), tag: 'waiting:other'}
    const self = {
        addEventListener: (name: string, handler: (event: unknown) => void) => handlers.set(name, handler),
        registration: {
            scope: 'https://dashboard.example/',
            showNotification: vi.fn(),
            getNotifications: vi.fn(async (_filter?: {tag: string}) => [matching, unrelated]),
        },
        location: {origin: 'https://dashboard.example'},
        clients: {matchAll: vi.fn(async () => [{visibilityState: 'visible'}])},
    }
    new Function('self', source)(self)
    async function push(payload: unknown) {
        let pending: Promise<unknown> | undefined
        handlers.get('push')!({data: {json: () => payload}, waitUntil: (promise: Promise<unknown>) => {pending = promise}})
        await pending
    }
    return {self, matching, unrelated, push}
}

describe('service worker notification cleanup', () => {
    it('closes only the resolved tag even with a visible app, without displaying another notification', async () => {
        const {self, matching, unrelated, push} = worker()
        await push({kind: 'close', tag: 'waiting:s'})
        expect(matching.close).toHaveBeenCalledOnce()
        expect(unrelated.close).not.toHaveBeenCalled()
        expect(self.registration.showNotification).not.toHaveBeenCalled()
    })

    it('also closes the opaque tag a locked push was shown under', async () => {
        const {self, push} = worker()
        const opaque = {close: vi.fn(), tag: 'ab12'}
        self.registration.getNotifications.mockImplementation(async (filter?: {tag: string}) => (filter?.tag === 'ab12' ? [opaque] : []))
        await push({kind: 'close', tag: 'waiting:s', also: ['ab12']})
        expect(opaque.close).toHaveBeenCalledOnce()
    })
})
