import {readFileSync} from 'node:fs'
import {describe, expect, it, vi} from 'vitest'
import samples from './test-data/push-samples.json'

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
    const fetch = vi.fn(async () => ({status: 204}))
    new Function('self', 'fetch', source)(self, fetch)
    async function push(payload: unknown) {
        let pending: Promise<unknown> | undefined
        handlers.get('push')!({data: {json: () => payload}, waitUntil: (promise: Promise<unknown>) => {pending = promise}})
        await pending
    }
    async function dismiss(notification: object) {
        let pending: Promise<unknown> | undefined
        handlers.get('notificationclose')!({notification, waitUntil: (promise: Promise<unknown>) => {pending = promise}})
        await pending
    }
    return {self, matching, unrelated, push, dismiss, fetch}
}

describe('service worker notification cleanup', () => {
    it('drops expired cooling pushes but shows fresh cooling and old questions', async () => {
        const {self, push} = worker()
        self.clients.matchAll.mockResolvedValue([])
        const now = vi.spyOn(Date, 'now').mockReturnValue(Date.UTC(2026, 10, 22))
        try {
            await push(samples.cooling)
            expect(self.registration.showNotification).not.toHaveBeenCalled()
            await push(samples.question)
            now.mockReturnValue(Date.UTC(2026, 10, 21, 12, 4))
            await push(samples.cooling)
            expect(self.registration.showNotification.mock.calls.map(call => call[0])).toEqual([
                samples.question.title, samples.cooling.title,
            ])
        } finally {
            now.mockRestore()
        }
    })

    it('closes only the resolved tag even with a visible app, without displaying another notification', async () => {
        const {self, matching, unrelated, push} = worker()
        await push({kind: 'close', tag: 'waiting:s'})
        expect(matching.close).toHaveBeenCalledOnce()
        expect(unrelated.close).not.toHaveBeenCalled()
        expect(self.registration.showNotification).not.toHaveBeenCalled()
    })

    it('posts the swiped tag and its proof to the worker scope without ambient credentials', async () => {
        const {self, push, dismiss, fetch} = worker()
        self.clients.matchAll.mockResolvedValue([])
        await push({kind: 'notification', tag: 'waiting:s', title: 'Needs input', dismiss: 'proof'})
        const [, options] = self.registration.showNotification.mock.calls[0]!
        await dismiss(options)
        expect(fetch).toHaveBeenCalledWith('https://dashboard.example/api/push/dismiss', {
            method: 'POST', credentials: 'omit', headers: {'Content-Type': 'application/json'},
            body: JSON.stringify({tag: 'waiting:s', proof: 'proof'}),
        })
        await dismiss({tag: 'old'})
        expect(fetch).toHaveBeenCalledOnce()
    })

    it('also closes the opaque tag a locked push was shown under', async () => {
        const {self, push} = worker()
        const opaque = {close: vi.fn(), tag: 'ab12'}
        self.registration.getNotifications.mockImplementation(async (filter?: {tag: string}) => (filter?.tag === 'ab12' ? [opaque] : []))
        await push({kind: 'close', tag: 'waiting:s', also: ['ab12']})
        expect(opaque.close).toHaveBeenCalledOnce()
    })
})
