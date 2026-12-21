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

    it("persists every diff preview choice and rejects invalid stored values", () => {
        expect(settings.diffPreview).toBe(10)
        for (const value of ["collapsed", 5, 10, 15, 20, 40, "all"] as const) {
            updateSettings({diffPreview: value})
            reloadSettings()
            expect(settings.diffPreview).toBe(value)
        }
        localStorage.setItem("jailbee.diffPreview", "invalid")
        reloadSettings()
        expect(settings.diffPreview).toBe(10)
    })

    it("defaults to showing unavailable menu items and persists the hide choice", () => {
        expect(settings.hideUnavailableMenuItems).toBe(false)
        updateSettings({hideUnavailableMenuItems: true})
        reloadSettings()
        expect(settings.hideUnavailableMenuItems).toBe(true)
        expect(readItem("jailbee.hideUnavailableMenuItems")).toBe("1")
    })

    it("defaults reader motion to fast and persists supported speeds", () => {
        expect(settings.readerSpeed).toBe("fast")
        for (const speed of ["off", "fast", "normal", "slow"] as const) {
            updateSettings({readerSpeed: speed})
            expect(readItem("jailbee.readerSpeed")).toBe(speed)
            reloadSettings()
            expect(settings.readerSpeed).toBe(speed)
        }
        localStorage.setItem("jailbee.readerSpeed", "invalid")
        reloadSettings()
        expect(settings.readerSpeed).toBe("fast")
    })

    it("keeps toasts 10 s by default and persists the chosen duration", () => {
        expect(settings.toastDuration).toBe(10)
        for (const value of [5, 20, "until-dismissed"] as const) {
            updateSettings({toastDuration: value})
            reloadSettings()
            expect(settings.toastDuration).toBe(value)
        }
        expect(readItem("jailbee.toastDuration")).toBe("until-dismissed")
        updateSettings({toastDuration: 10})
    })

    it("orders menus by recent use by default and persists another menu order", () => {
        expect(settings.menuOrder).toBe("recent")
        updateSettings({menuOrder: "name"})
        reloadSettings()
        expect(settings.menuOrder).toBe("name")
        expect(readItem("jailbee.menuOrder")).toBe("name")
    })

    it("keeps the details pane on the right by default and persists another side", () => {
        expect(settings.detailsPaneSide).toBe("right")
        for (const side of ["bottom", "auto", "right"] as const) {
            updateSettings({detailsPaneSide: side})
            reloadSettings()
            expect(settings.detailsPaneSide).toBe(side)
            expect(readItem("jailbee.detailsPaneSide")).toBe(side)
        }
        for (const garbage of ["left", "", "Bottom"]) {
            localStorage.setItem("jailbee.detailsPaneSide", garbage)
            reloadSettings()
            expect(settings.detailsPaneSide).toBe("right")
        }
    })

    it("has no bottom pane height until one is chosen and keeps only usable stored heights", () => {
        expect(settings.detailsPaneHeight).toBeNull()
        updateSettings({detailsPaneHeight: 312})
        reloadSettings()
        expect(settings.detailsPaneHeight).toBe(312)
        expect(readItem("jailbee.detailsPaneHeight")).toBe("312")
        localStorage.setItem("jailbee.detailsPaneHeight", "200")
        reloadSettings()
        expect(settings.detailsPaneHeight).toBe(200)
        for (const garbage of ["199", "tall", "", "Infinity"]) {
            localStorage.setItem("jailbee.detailsPaneHeight", garbage)
            reloadSettings()
            expect(settings.detailsPaneHeight).toBeNull()
        }
        updateSettings({detailsPaneHeight: null})
        reloadSettings()
        expect(settings.detailsPaneHeight).toBeNull()
    })

    it("restores the previous theme after e-ink mode and reload", () => {
        updateSettings({theme: "dark"})
        updateSettings({einkMode: true})
        expect(settings.theme).toBe("eink")
        expect(settings.displayProfile).toBe("eink")
        reloadSettings()
        expect(settings.einkMode).toBe(true)
        updateSettings({einkMode: false})
        expect(settings.theme).toBe("dark")
        expect(settings.displayProfile).toBe("normal")
    })

    it.each(["jailbee.theme", "jailbee.displayProfile"])("migrates legacy %s", key => {
        localStorage.setItem(key, "eink")
        reloadSettings()
        expect(settings.einkMode).toBe(true)
        expect(settings.theme).toBe("eink")
        expect(settings.displayProfile).toBe("eink")
        expect(readItem("jailbee.einkMode")).toBe("1")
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

    it("migrates named widths and applies character widths and full width", () => {
        startSettings()
        for (const [old, value] of [["narrow", 80], ["medium", 105], ["wide", 120], ["full", "full"]] as const) {
            localStorage.setItem("jailbee.contentWidth", old)
            reloadSettings()
            expect(settings.contentWidth).toBe(value)
            expect(readItem("jailbee.contentWidth")).toBe(String(value))
        }
        updateSettings({contentWidth: 55})
        expect(document.documentElement.style.getPropertyValue("--content-width")).toBe("55ch")
        reloadSettings()
        expect(settings.contentWidth).toBe(55)
        updateSettings({contentWidth: "full"})
        expect(document.documentElement.style.getPropertyValue("--content-width")).toBe("none")
    })

    it.each(["constructor", "toString", "__proto__"])("rejects inherited width name %s", raw => {
        startSettings()
        localStorage.setItem("jailbee.contentWidth", raw)
        reloadSettings()
        expect(settings.contentWidth).toBe(80)
        expect(document.documentElement.style.getPropertyValue("--content-width")).toBe("80ch")
        expect(readItem("jailbee.contentWidth")).toBe(raw)
    })

    it("remembers choices per device across a reload", () => {
        updateSettings({theme: "dark", bodyFontSize: 18, showThinking: true})
        reloadSettings()
        expect(settings.theme).toBe("dark")
        expect(settings.bodyFontSize).toBe(18)
        expect(settings.showThinking).toBe(true)
        expect(readItem("jailbee.showThinking")).toBe("1")
    })

    it("defaults to live-only sessions and remembers opting out", () => {
        expect(settings.liveSessionsOnly).toBe(true)
        updateSettings({liveSessionsOnly: false})
        reloadSettings()
        expect(settings.liveSessionsOnly).toBe(false)
        expect(readItem("jailbee.liveSessionsOnly")).toBe("0")
        localStorage.setItem("jailbee.liveSessionsOnly", "garbage")
        reloadSettings()
        expect(settings.liveSessionsOnly).toBe(true)
    })

    it("shows the conversation container card by default and remembers opting out", () => {
        expect(settings.sessionContainerCard).toBe(true)
        updateSettings({sessionContainerCard: false})
        reloadSettings()
        expect(settings.sessionContainerCard).toBe(false)
        expect(readItem("jailbee.sessionContainerCard")).toBe("0")
        localStorage.setItem("jailbee.sessionContainerCard", "garbage")
        reloadSettings()
        expect(settings.sessionContainerCard).toBe(true)
    })

    it("defaults the reader card to 85 percent and remembers only valid opacity percentages", () => {
        expect(settings.readerCardOpacity).toBe(85)
        updateSettings({readerCardOpacity: 30})
        reloadSettings()
        expect(settings.readerCardOpacity).toBe(30)
        for (const invalid of ['', '29', '101', 'NaN', '65.5']) {
            localStorage.setItem('jailbee.readerCardOpacity', invalid)
            reloadSettings()
            expect(settings.readerCardOpacity).toBe(85)
        }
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
