// Execute the shipped worker at its PushEvent/NotificationEvent boundary, no provider.
import {readFileSync} from 'node:fs'
import {runInNewContext} from 'node:vm'
import {expect, it, vi} from 'vitest'

it('resolves the scope-relative push URL under a sub-path proxy and navigates an existing app window on click', async () => {
    const handlers: Record<string, (event: unknown) => void> = {}
    const showNotification = vi.fn()
    const navigate = vi.fn().mockResolvedValue(undefined)
    const focus = vi.fn().mockResolvedValue(undefined)
    const matchAll = vi.fn().mockResolvedValue([])
    const openWindow = vi.fn()
    runInNewContext(readFileSync('public/notification-worker.js', 'utf8'), {
        URL, self: {addEventListener: (name: string, callback: (event: unknown) => void) => handlers[name] = callback,
            location: {origin: 'https://dashboard.example'},
            registration: {scope: 'https://dashboard.example/jb/', showNotification}, clients: {matchAll, openWindow}},
    })
    let pending: Promise<unknown> = Promise.resolve()
    handlers.push!({data: {json: () => ({kind: 'notification', tag: 'waiting:s', title: 'Needs input', body: 'Help', url: './#/repos/alpha/sessions/claude/s'})}, waitUntil: (promise: Promise<unknown>) => pending = promise})
    await pending
    const branding = {icon: 'https://dashboard.example/jb/icon-192.png', badge: 'https://dashboard.example/jb/badge-96.png'}
    expect(showNotification).toHaveBeenCalledWith('Needs input', {...branding, body: 'Help', tag: 'waiting:s', data: {url: 'https://dashboard.example/jb/#/repos/alpha/sessions/claude/s'}})
    matchAll.mockResolvedValue([{url: 'https://dashboard.example/jb/#/', navigate, focus}])
    const close = vi.fn()
    handlers.notificationclick!({notification: {close, data: {url: 'https://dashboard.example/jb/#/repos/alpha/sessions/claude/s'}}, waitUntil: (promise: Promise<unknown>) => pending = promise})
    await pending
    expect(close).toHaveBeenCalled()
    expect(navigate).toHaveBeenCalledWith('https://dashboard.example/jb/#/repos/alpha/sessions/claude/s')
    expect(focus).toHaveBeenCalled()
    expect(openWindow).not.toHaveBeenCalled()
})

it('opens a command question push target under the service worker scope', async () => {
    const handlers: Record<string, (event: unknown) => void> = {}
    const showNotification = vi.fn()
    const openWindow = vi.fn().mockResolvedValue(undefined)
    runInNewContext(readFileSync('public/notification-worker.js', 'utf8'), {
        URL, self: {addEventListener: (name: string, callback: (event: unknown) => void) => handlers[name] = callback,
            location: {origin: 'https://dashboard.example'}, registration: {scope: 'https://dashboard.example/jb/', showNotification},
            clients: {matchAll: vi.fn().mockResolvedValue([]), openWindow}},
    })
    let pending: Promise<unknown> = Promise.resolve()
    handlers.push!({data: {json: () => ({kind: 'notification', tag: 'q', title: 'Question', url: './#/?commandQuestion=9:2'})}, waitUntil: (promise: Promise<unknown>) => pending = promise})
    await pending
    handlers.notificationclick!({notification: {close: vi.fn(), data: showNotification.mock.calls[0]![1].data}, waitUntil: (promise: Promise<unknown>) => pending = promise})
    await pending
    expect(openWindow).toHaveBeenCalledWith('https://dashboard.example/jb/#/?commandQuestion=9:2')
})

it('shows a content-free push as is and opens the dashboard root on click, with no content deep link', async () => {
    const handlers: Record<string, (event: unknown) => void> = {}
    const showNotification = vi.fn()
    const openWindow = vi.fn().mockResolvedValue(undefined)
    const matchAll = vi.fn().mockResolvedValue([])
    runInNewContext(readFileSync('public/notification-worker.js', 'utf8'), {
        URL, self: {addEventListener: (name: string, callback: (event: unknown) => void) => handlers[name] = callback,
            location: {origin: 'https://dashboard.example'},
            registration: {scope: 'https://dashboard.example/jb/', showNotification}, clients: {matchAll, openWindow}},
    })
    let pending: Promise<unknown> = Promise.resolve()
    handlers.push!({data: {json: () => ({kind: 'notification', tag: 'waiting:s', title: 'JailBee: new notification', body: '', url: './#/'})}, waitUntil: (promise: Promise<unknown>) => pending = promise})
    await pending
    expect(showNotification).toHaveBeenCalledWith('JailBee: new notification', expect.objectContaining({body: '', tag: 'waiting:s', data: {url: 'https://dashboard.example/jb/#/'}}))
    handlers.notificationclick!({notification: {close: vi.fn(), data: showNotification.mock.calls[0]![1].data}, waitUntil: (promise: Promise<unknown>) => pending = promise})
    await pending
    expect(openWindow).toHaveBeenCalledWith('https://dashboard.example/jb/#/')
})
