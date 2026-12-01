import {beforeEach, describe, expect, it, vi} from "vitest"
import {readItem} from "./storage"
import {THEMES, availableThemes, reloadSettings, settings, startSettings, updateSettings} from "./settings"

function stubScheme(dark: boolean | null) {
    // null: the system reports no preference (neither dark nor light matches).
    vi.stubGlobal("matchMedia", (query: string) => ({
        matches: dark === null ? false : query.includes("dark") ? dark : query.includes("light"),
        media: query,
        addEventListener: () => {},
        removeEventListener: () => {},
    }))
}

describe("settings", () => {
    beforeEach(() => {
        stubScheme(false)
        reloadSettings()
    })

    it("defaults scale by pointer and persists and applies a chosen scale", () => {
        expect(settings.interfaceScale).toBe(90)
        vi.stubGlobal("matchMedia", (query: string) => ({matches: query === "(pointer: coarse)", addEventListener: () => {}}))
        reloadSettings()
        expect(settings.interfaceScale).toBe(100)
        startSettings()
        updateSettings({interfaceScale: 80})
        expect(document.documentElement.style.getPropertyValue("--interface-scale")).toBe("0.8")
        reloadSettings()
        expect(settings.interfaceScale).toBe(80)
        expect(readItem("jailbee.interfaceScale")).toBe("80")
        localStorage.setItem("jailbee.interfaceScale", "95")
        reloadSettings()
        expect(settings.interfaceScale).toBe(100)
    })

    it("has no palette setting: a stored blue palette is ignored", () => {
        localStorage.setItem("jailbee.palette", "blue")
        reloadSettings()
        startSettings()
        expect("palette" in settings).toBe(false)
        expect(document.documentElement.dataset.palette).toBeUndefined()
        updateSettings({theme: "dark"})
        reloadSettings()
        expect(settings.theme).toBe("dark")
    })

    it("defaults the theme to the device's colour scheme", () => {
        stubScheme(true)
        reloadSettings()
        startSettings()
        expect(settings.theme).toBe("auto")
        expect(document.documentElement.dataset.theme).toBe("dark")
        stubScheme(false)
        reloadSettings()
        expect(settings.theme).toBe("auto")
        // Re-applying the same Auto setting also resolves the current scheme.
        updateSettings({bodyFontSize: 17})
        expect(document.documentElement.dataset.theme).toBe("light")
    })

    it("resolves Auto to dark when the system reports no scheme", () => {
        stubScheme(null)
        reloadSettings()
        startSettings()
        expect(settings.theme).toBe("auto")
        expect(document.documentElement.dataset.theme).toBe("dark")
        vi.stubGlobal("matchMedia", () => { throw new Error("unsupported") })
        updateSettings({bodyFontSize: 18})
        expect(document.documentElement.dataset.theme).toBe("dark")
    })

    it("updates Auto when the device scheme changes without overriding an explicit theme", () => {
        let dark = false
        let change: (() => void) | undefined
        vi.stubGlobal("matchMedia", (query: string) => ({
            get matches() { return query.includes("dark") ? dark : !dark },
            addEventListener: (_event: string, listener: () => void) => { change = listener },
        }))
        startSettings()
        expect(document.documentElement.dataset.theme).toBe("light")
        dark = true
        change?.()
        expect(document.documentElement.dataset.theme).toBe("dark")
        updateSettings({theme: "light"})
        change?.()
        expect(document.documentElement.dataset.theme).toBe("light")
    })

    it("applies the theme and font sizes to the document root", () => {
        startSettings(document.documentElement)
        updateSettings({theme: "eink"})
        expect(document.documentElement.dataset.theme).toBe("eink")
        updateSettings({bodyFontSize: 20, codeFontSize: 15})
        expect(document.documentElement.style.getPropertyValue("--font-size-body")).toBe("20px")
        expect(document.documentElement.style.getPropertyValue("--font-size-code")).toBe("15px")
    })

    it("drives the content-width custom property from the preset and remembers it", () => {
        const root = document.documentElement
        startSettings(root)
        expect(settings.contentWidth).toBe("narrow")
        expect(root.style.getPropertyValue("--content-width")).toBe("48rem")
        for (const [preset, value] of [["medium", "64rem"], ["wide", "80rem"], ["full", "none"]] as const) {
            updateSettings({contentWidth: preset})
            expect(root.style.getPropertyValue("--content-width")).toBe(value)
        }
        reloadSettings()
        expect(settings.contentWidth).toBe("full")
        localStorage.setItem("jailbee.contentWidth", "huge")
        reloadSettings()
        expect(settings.contentWidth).toBe("narrow")
    })

    it("remembers choices per device across a reload", () => {
        updateSettings({theme: "dark", bodyFontSize: 18, showThinking: true})
        reloadSettings()
        expect(settings.theme).toBe("dark")
        expect(settings.bodyFontSize).toBe(18)
        expect(settings.showThinking).toBe(true)
        expect(readItem("jailbee.showThinking")).toBe("1")
    })

    it("defaults to live-only sessions and direct opening, and remembers opting out", () => {
        expect(settings.liveSessionsOnly).toBe(true)
        expect(settings.openOnlyLiveSession).toBe(true)
        updateSettings({liveSessionsOnly: false, openOnlyLiveSession: false})
        reloadSettings()
        expect(settings.liveSessionsOnly).toBe(false)
        expect(settings.openOnlyLiveSession).toBe(false)
        expect(readItem("jailbee.liveSessionsOnly")).toBe("0")
        expect(readItem("jailbee.openOnlyLiveSession")).toBe("0")
        localStorage.setItem("jailbee.liveSessionsOnly", "garbage")
        localStorage.setItem("jailbee.openOnlyLiveSession", "garbage")
        reloadSettings()
        expect(settings.liveSessionsOnly).toBe(true)
        expect(settings.openOnlyLiveSession).toBe(true)
    })

    it("shows the title bar by default and remembers hiding it", () => {
        expect(settings.showTitleBar).toBe(true)
        updateSettings({showTitleBar: false})
        reloadSettings()
        expect(settings.showTitleBar).toBe(false)
        expect(readItem("jailbee.showTitleBar")).toBe("0")
    })

    it("keeps e-ink follow off by default and remembers opting in", () => {
        expect(settings.einkFollow).toBe(false)
        updateSettings({einkFollow: true})
        reloadSettings()
        expect(settings.einkFollow).toBe(true)
        expect(readItem("jailbee.einkFollow")).toBe("1")
    })

    it("remembers the container filter and rejects unknown values", () => {
        expect(settings.containerFilter).toBe("all")
        updateSettings({containerFilter: "active"})
        reloadSettings()
        expect(settings.containerFilter).toBe("active")
        localStorage.setItem("jailbee.containerFilter", "paused")
        reloadSettings()
        expect(settings.containerFilter).toBe("all")
    })

    it("defaults page step to 100 and persists only supported percentages", () => {
        expect(settings.pageStep).toBe(100)
        for (const pageStep of [90, 75, 66, 50, 100] as const) {
            updateSettings({pageStep})
            reloadSettings()
            expect(settings.pageStep).toBe(pageStep)
            expect(readItem("jailbee.pageStep")).toBe(String(pageStep))
        }
        for (const garbage of ["0", "99", "0.75", "fast", ""]) {
            localStorage.setItem("jailbee.pageStep", garbage)
            reloadSettings()
            expect(settings.pageStep).toBe(100)
        }
    })

    it("ignores obsolete stored page controls", () => {
        localStorage.setItem("jailbee.pageControls", "side")
        reloadSettings()
        expect(settings).not.toHaveProperty("pageControls")
        expect(settings.pageStep).toBe(100)
    })

    it("keeps font sizes within a readable range", () => {
        updateSettings({bodyFontSize: 4, codeFontSize: 400})
        expect(settings.bodyFontSize).toBe(12)
        expect(settings.codeFontSize).toBe(28)
    })

    it("ignores stored garbage", () => {
        localStorage.setItem("jailbee.theme", "neon")
        localStorage.setItem("jailbee.bodyFontSize", "huge")
        reloadSettings()
        expect(settings.theme).toBe("auto")
        expect(settings.bodyFontSize).toBe(16)
    })

    it("works with defaults and in memory when storage is unavailable", () => {
        vi.spyOn(Storage.prototype, "getItem").mockImplementation(() => {
            throw new Error("denied")
        })
        vi.spyOn(Storage.prototype, "setItem").mockImplementation(() => {
            throw new Error("denied")
        })
        reloadSettings()
        expect(settings.theme).toBe("auto")
        expect(settings.showThinking).toBe(false)
        updateSettings({theme: "dark"})
        expect(settings.theme).toBe("dark")
    })

    it("keeps the display profile separate from the theme", () => {
        startSettings(document.documentElement)
        expect(settings.displayProfile).toBe("normal")
        updateSettings({displayProfile: "eink"})
        expect(document.documentElement.dataset.profile).toBe("eink")
        expect(readItem("jailbee.displayProfile")).toBe("eink")
        updateSettings({theme: "light"})
        expect(document.documentElement.dataset.profile).toBe("eink")
        expect(document.documentElement.dataset.theme).toBe("light")
        updateSettings({displayProfile: "normal"})
        reloadSettings()
        expect(settings.displayProfile).toBe("normal")
    })

    it("turns the e-ink profile on when the e-ink theme is chosen", () => {
        updateSettings({theme: "eink"})
        expect(settings.displayProfile).toBe("eink")
        expect(readItem("jailbee.displayProfile")).toBe("eink")
        reloadSettings()
        expect(settings.displayProfile).toBe("eink")
    })

    it("resolves a dark theme to the e-ink theme under the e-ink profile", () => {
        updateSettings({theme: "dark"})
        updateSettings({displayProfile: "eink"})
        expect(settings.theme).toBe("eink")
        updateSettings({theme: "dark"})
        expect(settings.theme).toBe("eink")
        expect(readItem("jailbee.theme")).toBe("eink")
    })

    it("keeps light with the e-ink profile and leaves the theme when the profile returns to normal", () => {
        updateSettings({theme: "light", displayProfile: "eink"})
        expect(settings.theme).toBe("light")
        updateSettings({displayProfile: "normal"})
        expect(settings.theme).toBe("light")
        updateSettings({theme: "eink"})
        updateSettings({displayProfile: "normal"})
        expect(settings.theme).toBe("eink")
        expect(settings.displayProfile).toBe("normal")
    })

    it("normalises a stored dark theme with the e-ink profile on load", () => {
        localStorage.setItem("jailbee.theme", "dark")
        localStorage.setItem("jailbee.displayProfile", "eink")
        reloadSettings()
        expect(settings.theme).toBe("eink")
        expect(settings.displayProfile).toBe("eink")
    })

    it("offers only light and e-ink under the e-ink profile", () => {
        expect(availableThemes("normal")).toEqual(THEMES)
        expect(availableThemes("eink")).toEqual(["light", "eink"])
    })
})
