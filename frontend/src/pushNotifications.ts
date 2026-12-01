import {apiFetch} from './api'

export function pushSupported(): boolean {
    return globalThis.isSecureContext === true && 'serviceWorker' in navigator && typeof PushManager !== 'undefined'
}

async function worker(): Promise<ServiceWorkerRegistration> {
    return navigator.serviceWorker.register('./notification-worker.js', {scope: './'})
}

/** Called only after the settings gesture grants Notification permission. */
export async function enablePush(): Promise<boolean> {
    if (!pushSupported() || Notification.permission !== 'granted') return false
    const registration = await worker()
    const {public_key} = await apiFetch<{public_key: string}>('/api/push/key')
    const bytes = atob(public_key.replace(/-/g, '+').replace(/_/g, '/'))
    const applicationServerKey = Uint8Array.from(bytes, c => c.charCodeAt(0))
    const subscription = await registration.pushManager.getSubscription()
        ?? await registration.pushManager.subscribe({userVisibleOnly: true, applicationServerKey})
    await apiFetch('/api/push/subscription', {method: 'PUT', body: JSON.stringify(subscription.toJSON())})
    return true
}

/** Restore only: page loads never prompt permission or contact an enrollment provider. */
export async function restorePush(): Promise<boolean> {
    if (!pushSupported() || Notification.permission !== 'granted') return false
    const registration = await worker()
    const subscription = await registration.pushManager.getSubscription()
    if (!subscription) return false
    const status = await apiFetch<{subscribed: boolean}>('/api/push/subscription')
    return status.subscribed
}

export async function disablePush(): Promise<void> {
    await apiFetch('/api/push/subscription', {method: 'DELETE'})
    if (!pushSupported()) return
    const subscription = await (await worker()).pushManager.getSubscription()
    await subscription?.unsubscribe()
}

/** Closes every notification the worker showed (a push is shown by the worker, not the page).
 * Used when the session locks, so no pushed content stays readable in the OS tray. */
export async function closePushNotifications(): Promise<void> {
    if (!pushSupported()) return
    try {
        const registration = await navigator.serviceWorker.getRegistration('./')
        if (!registration) return
        for (const notification of await registration.getNotifications()) notification.close()
    } catch {
        // No worker or no permission: nothing was shown that could be closed.
    }
}
