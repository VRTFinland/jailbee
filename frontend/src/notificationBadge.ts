import markIcon from "../public/icon-192.png?inline"

// Permission-independent tab attention, driven only by service notifications.
export function createNotificationBadge() {
    const existing = document.querySelector<HTMLLinkElement>('link[rel="icon"]')
    const icon = existing ?? document.createElement('link')
    const original = icon.getAttribute('href') ?? '/icon-192.png'
    const originalType = icon.getAttribute('type')
    let objectUrl: string | null = null
    icon.rel = 'icon'
    if (!existing) document.head.append(icon)
    function update(count: number, labels: string[] = []) {
        const title = [...labels.filter(label => label && label !== 'JailBee'), 'JailBee'].join(' - ')
        document.title = count > 0 ? `(${count}) ${title}` : title
        if (count === 0) {
            icon.setAttribute('href', original)
            if (originalType) icon.type = originalType
            else icon.removeAttribute('type')
            return
        }
        // The existing icon (inlined: an SVG used as an image loads no external
        // files) with a honey-yellow dot in the top-right corner. The colours are
        // literal, not design tokens: a favicon is rendered by the browser chrome
        // outside the page, so CSS variables and the page theme do not reach it.
        // The dot's thin dark ring keeps it visible on light and dark tab strips.
        // The count is not drawn here: it lives in the document title.
        const svg = `<svg xmlns="http://www.w3.org/2000/svg" xmlns:xlink="http://www.w3.org/1999/xlink" viewBox="0 0 64 64"><image href="${markIcon}" xlink:href="${markIcon}" width="64" height="64"/><circle cx="50" cy="14" r="13" fill="#f5b700" stroke="#3b2a00" stroke-width="3"/></svg>`
        icon.type = 'image/svg+xml'
        // The artwork never changes. Keep one URL alive for the document so a
        // queued favicon fetch can complete even after the badge is cleared.
        objectUrl ??= URL.createObjectURL(new Blob([svg], {type: 'image/svg+xml'}))
        icon.href = objectUrl
    }
    return {update, dispose() {
        update(0)
        if (objectUrl !== null) URL.revokeObjectURL(objectUrl)
        objectUrl = null
        if (!existing) icon.remove()
    }}
}
