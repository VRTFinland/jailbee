import {beforeEach, afterEach, describe, expect, it, vi} from 'vitest'
import {closePushNotifications, enablePush, pushSupported, restorePush} from './pushNotifications'
import {apiFetch} from './api'
vi.mock('./api', () => ({apiFetch: vi.fn()}))

beforeEach(() => {vi.stubGlobal('isSecureContext', true); vi.stubGlobal('PushManager', class {}); vi.stubGlobal('Notification', {permission: 'granted'})})
afterEach(() => vi.unstubAllGlobals())

describe('device push enrollment', () => {
    it('registers a same-origin worker and persists an encrypted subscription', async () => {
        const subscription = {toJSON: () => ({endpoint: 'https://fcm.googleapis.com/send/test', keys: {auth: 'fake', p256dh: 'fake'}})}
        const subscribe = vi.fn().mockResolvedValue(subscription)
        const register = vi.fn().mockResolvedValue({pushManager: {getSubscription: vi.fn().mockResolvedValue(null), subscribe}})
        Object.defineProperty(navigator, 'serviceWorker', {configurable: true, value: {register}})
        vi.mocked(apiFetch).mockResolvedValue({public_key: 'BAAB'})
        expect(await enablePush()).toBe(true)
        expect(register).toHaveBeenCalledWith('./notification-worker.js', {scope: './'})
        expect(subscribe).toHaveBeenCalledWith({userVisibleOnly: true, applicationServerKey: expect.any(Uint8Array)})
        expect(apiFetch).toHaveBeenLastCalledWith('/api/push/subscription', {method: 'PUT', body: JSON.stringify(subscription.toJSON())})
    })
    it('does not enroll on restore or in an insecure context', async () => {
        const subscribe = vi.fn()
        Object.defineProperty(navigator, 'serviceWorker', {configurable: true, value: {register: vi.fn().mockResolvedValue({pushManager: {getSubscription: vi.fn().mockResolvedValue(null), subscribe}})}})
        expect(await restorePush()).toBe(false)
        expect(subscribe).not.toHaveBeenCalled()
        vi.stubGlobal('isSecureContext', false)
        expect(pushSupported()).toBe(false)
        expect(await enablePush()).toBe(false)
        expect(subscribe).not.toHaveBeenCalled()
    })
})

describe('closing pushed notifications', () => {
    it('closes every notification the worker shows, whatever its tag', async () => {
        const a = {close: vi.fn()}
        const b = {close: vi.fn()}
        const getNotifications = vi.fn().mockResolvedValue([a, b])
        Object.defineProperty(navigator, 'serviceWorker', {configurable: true, value: {getRegistration: vi.fn().mockResolvedValue({getNotifications})}})
        await closePushNotifications()
        expect(getNotifications).toHaveBeenCalledWith()
        expect(a.close).toHaveBeenCalledOnce()
        expect(b.close).toHaveBeenCalledOnce()
    })

    it('does nothing, and does not throw, without a registered worker', async () => {
        Object.defineProperty(navigator, 'serviceWorker', {configurable: true, value: {getRegistration: vi.fn().mockResolvedValue(undefined)}})
        await expect(closePushNotifications()).resolves.toBeUndefined()
    })
})
