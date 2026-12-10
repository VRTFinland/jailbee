/* Same-origin push receiver. It never reads login tokens or fetches credentials. */
self.addEventListener('push', event => {
    event.waitUntil((async () => {
        if (!event.data) return
        let payload
        try { payload = event.data.json() } catch { return }
        if (payload.kind === 'close' && typeof payload.tag === 'string') {
            // A resolution: close it whether or not an app window is visible.
            // "also" names the opaque tag a notice pushed while locked carries.
            const tags = [payload.tag, ...(Array.isArray(payload.also) ? payload.also.filter(t => typeof t === 'string') : [])]
            for (const tag of tags) {
                const shown = await self.registration.getNotifications({tag})
                for (const notification of shown) if (notification.tag === tag) notification.close()
            }
            return
        }
        if (payload.kind !== 'notification' || typeof payload.tag !== 'string' || typeof payload.title !== 'string') return
        if (typeof payload.stale_after === 'string' && Date.now() > Date.parse(payload.stale_after)) return
        const windows = await self.clients.matchAll({type: 'window', includeUncontrolled: true})
        if (windows.some(client => client.visibilityState === 'visible')) return
        const target = new URL(payload.url || './', self.registration.scope)
        if (target.origin !== self.location.origin || !target.href.startsWith(self.registration.scope)) return
        await self.registration.showNotification(payload.title, {
            body: typeof payload.body === 'string' ? payload.body : '',
            icon: new URL('icon-192.png', self.registration.scope).href,
            badge: new URL('badge-96.png', self.registration.scope).href,
            tag: payload.tag, data: {url: target.href, ...(typeof payload.dismiss === 'string' ? {dismiss: payload.dismiss} : {})},
        })
    })())
})
self.addEventListener('notificationclick', event => {
    event.notification.close()
    event.waitUntil((async () => {
        const target = new URL(event.notification.data?.url || './', self.registration.scope)
        if (target.origin !== self.location.origin || !target.href.startsWith(self.registration.scope)) return
        const windows = await self.clients.matchAll({type: 'window', includeUncontrolled: true})
        const client = windows.find(window => window.url.startsWith(self.registration.scope))
        if (client) {
            await client.navigate(target.href)
            await client.focus()
        } else await self.clients.openWindow(target.href)
    })())
})
self.addEventListener('notificationclose', event => {
    const {tag, data} = event.notification
    if (!tag || typeof data?.dismiss !== 'string') return
    event.waitUntil(fetch(new URL('api/push/dismiss', self.registration.scope).href, {
        method: 'POST', credentials: 'omit', headers: {'Content-Type': 'application/json'},
        body: JSON.stringify({tag, proof: data.dismiss}),
    }).catch(() => undefined))
})
self.addEventListener('install', event => event.waitUntil(self.skipWaiting()))
self.addEventListener('activate', event => event.waitUntil(self.clients.claim()))
