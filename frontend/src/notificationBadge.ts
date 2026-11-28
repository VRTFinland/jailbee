// Permission-independent tab attention, driven only by service notifications.
export function createNotificationBadge() {
    const existing = document.querySelector<HTMLLinkElement>('link[rel="icon"]')
    const icon = existing ?? document.createElement('link')
    const original = icon.getAttribute('href') ?? '/icon-192.png'
    const originalType = icon.getAttribute('type')
    let objectUrl: string | null = null
    icon.rel = 'icon'
    if (!existing) document.head.append(icon)
    function update(count: number) {
        if (objectUrl !== null) URL.revokeObjectURL(objectUrl)
        objectUrl = null
        document.title = count > 0 ? `(${count}) JailBee` : 'JailBee'
        if (count === 0) {
            icon.setAttribute('href', original)
            if (originalType) icon.type = originalType
            else icon.removeAttribute('type')
            return
        }
        // SVG data is numeric and static; no container-supplied text enters markup.
        // The colours are literal, not design tokens: a favicon is rendered by the
        // browser chrome outside the page, so CSS variables and the page theme do not
        // reach it. A fixed blue badge with white digits reads on light and dark tab strips.
        const label = count > 99 ? '99+' : String(count)
        const svg = `<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 64 64"><rect width="64" height="64" rx="12" fill="#1565c0"/><text x="32" y="43" text-anchor="middle" font-family="sans-serif" font-size="32" font-weight="bold" fill="#fff">${label}</text></svg>`
        icon.type = 'image/svg+xml'
        objectUrl = URL.createObjectURL(new Blob([svg], {type: 'image/svg+xml'}))
        icon.href = objectUrl
    }
    return {update, dispose() { update(0); if (!existing) icon.remove() }}
}
