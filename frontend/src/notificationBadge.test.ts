import {readFileSync} from "node:fs"
import {afterEach, expect, it, vi} from "vitest"
import {createNotificationBadge} from "./notificationBadge"

afterEach(() => document.head.querySelectorAll('link[rel="icon"]').forEach(link => link.remove()))

it("keeps the identical badge URL usable while Chrome finishes reading it", () => {
    const create = vi.fn((_blob: Blob) => "blob:dot")
    const revoke = vi.fn()
    Object.defineProperty(URL, "createObjectURL", {value: create, configurable: true})
    Object.defineProperty(URL, "revokeObjectURL", {value: revoke, configurable: true})
    const badge = createNotificationBadge()
    const icon = document.querySelector<HTMLLinkElement>('link[rel="icon"]')!
    badge.update(2)
    expect(icon.href).toBe("blob:dot")
    badge.update(0)
    expect(icon.getAttribute("href")).toBe("/icon-192.png")
    expect(revoke).not.toHaveBeenCalled()
    badge.update(1)
    expect(icon.href).toBe("blob:dot")
    expect(create).toHaveBeenCalledTimes(1)
})

it("draws the dot on the page's own favicon image, not on other artwork", async () => {
    const link = document.createElement("link")
    link.rel = "icon"
    link.href = "/icon-192.png"
    document.head.append(link)
    const create = vi.fn((_blob: Blob) => "blob:dot")
    Object.defineProperty(URL, "createObjectURL", {value: create, configurable: true})
    Object.defineProperty(URL, "revokeObjectURL", {value: vi.fn(), configurable: true})
    createNotificationBadge().update(3)
    const svg = await create.mock.calls[0]![0].text()
    const icon = readFileSync("public/icon-192.png").toString("base64")
    expect(svg).toContain(`data:image/png;base64,${icon}`)
    expect(svg).toContain('fill="#f5b700"')
})

it('keeps the favicon fetchable through a brief question and releases it on dispose', () => {
    const create = vi.fn(() => 'blob:dot')
    const revoke = vi.fn()
    Object.defineProperty(URL, 'createObjectURL', {value: create, configurable: true})
    Object.defineProperty(URL, 'revokeObjectURL', {value: revoke, configurable: true})
    const badge = createNotificationBadge()
    badge.update(1)
    badge.update(0)
    expect(revoke).not.toHaveBeenCalled()
    badge.update(1)
    expect(create).toHaveBeenCalledOnce()
    badge.dispose()
    expect(revoke).toHaveBeenCalledExactlyOnceWith('blob:dot')
})
