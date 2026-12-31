import {afterAll, describe, expect, inject, it, vi} from "vitest"
import {flushPromises, mount, type VueWrapper} from "@vue/test-utils"
import {createMemoryHistory} from "vue-router"
import {createAppRouter} from "../router"
import GalleryView from "./GalleryView.vue"

function mountGallery() {
    return mount(GalleryView, {global: {plugins: [createAppRouter(createMemoryHistory())]}})
}

// One gallery is a large tree: the tests that only read it share one, or the worker runs out of memory.
let shared: VueWrapper | undefined
const gallery = () => shared ??= mountGallery()
afterAll(() => shared?.unmount())

// The gallery is the visual reference of the design system (#167): every
// theme in both display profiles, each showing the colour roles and the type
// scale. Later tickets add the UI primitives to each panel.
const THEMES = ["Light", "Dark", "E-ink"]
const PROFILES = ["normal", "e-ink"]

// Every mount renders the full six-panel gallery; allow for full-suite contention.
describe("GalleryView", {timeout: inject("galleryTimeout")}, () => {
    it("shows one panel per theme and display profile", () => {
        const wrapper = gallery()
        const names = wrapper.findAll("section[data-palette][aria-label]").map((s) => s.attributes("aria-label"))
        expect(names).toEqual(["JailBee"].flatMap((a) => THEMES.flatMap((t) => PROFILES.map((p) => `${a} palette, ${t} theme, ${p} profile`))))
    })

    it("scopes each panel to its theme and profile", () => {
        const wrapper = gallery()
        const panel = wrapper.get('section[aria-label="JailBee palette, Dark theme, e-ink profile"]')
        expect(panel.attributes("data-theme")).toBe("dark")
        expect(panel.attributes("data-profile")).toBe("eink")
    })

    it("names every colour role and type role in each panel", () => {
        const wrapper = gallery()
        for (const panel of wrapper.findAll("section[data-palette][aria-label]")) {
            const text = panel.text()
            for (const role of ["surface", "on-surface", "primary", "on-primary-container", "error-container",
                "outline-variant", "panel-bg", "phase-booting", "phase-failed-container", "indicator-load-ok", "indicator-load-mid", "indicator-load-hi", "indicator-git-ahead", "indicator-git-behind", "indicator-pr", "indicator-network"]) {
                expect(text).toContain(`--md-${role}`)
            }
            for (const role of ["Title large", "Body medium", "Label small"]) expect(text).toContain(role)
        }
    })

    it("shows the bundled dashboard icon inventory in every theme and profile", () => {
        const names = ["campaign", "visibility", "home", "check", "theme-toggle", "pin", "cpu", "memory", "density-small", "collapse-content", "expand-content", "edit-square", "lock", "globe", "cards", "active", "all", "chat", "question", "menu", "back", "forward", "delete", "close", "expand", "collapse", "page-up", "page-down",
            "jump", "start", "end", "settings", "add", "remove", "waiting", "working", "idle", "error",
            "running", "stopped", "booting", "autostart", "job", "success", "failure",
            "outbox", "delete-sweep", "open-in-new", "upload", "link", "link-off", "sync", "merge", "download", "alt-route",
            "difference", "fork", "commit", "edit", "key", "smart-toy", "shield", "lock-open", "restart", "history", "article", "content-copy",
            "save", "photo-camera", "dns", "hard-drive", "eject", "hub", "more-horiz", "build", "stethoscope", "data-usage",
            "layers", "group", "notifications", "help", "logout", "keyboard", "deployed-code", "folder-open",
            "call-split", "filter", "refresh", "folder", "code", "child", "mail", "warning", "swap-horiz", "speed", "pane-right", "pane-bottom"]
        const wrapper = gallery()
        for (const panel of wrapper.findAll("section[data-palette][aria-label]")) {
            const icons = panel.findAll('.group').find(group => group.get('.group-title').text() === 'Icons')!.findAll('[role="img"]').map((icon) => icon.attributes("aria-label"))
            expect(icons).toEqual(names)
            const text = panel.text()
            for (const name of names) expect(text).toContain(name)
        }
    })

    it("shows the keycap style in every panel", () => {
        const wrapper = gallery()
        for (const panel of wrapper.findAll("section[data-palette][aria-label]")) {
            const keys = panel.findAll('.group').find((group) => group.get('.group-title').text() === 'Keys')!
            expect(keys.findAll('kbd').map((k) => k.text())).toEqual(['Ctrl', 'K', 'Shift', 'Enter'])
        }
    })

    it("shows native links and their inert alternatives in the reader gallery", async () => {
        vi.stubGlobal("IntersectionObserver", undefined)
        vi.stubGlobal("fetch", vi.fn(async () => new Response(new Blob(["sample"]))))
        const create = vi.spyOn(URL, "createObjectURL").mockReturnValue("blob:gallery")
        const revoke = vi.spyOn(URL, "revokeObjectURL").mockImplementation(() => {})
        const wrapper = mountGallery()
        try {
            await flushPromises()
            const group = (title: string) => wrapper.findAll(".group").find(group => group.get(".group-title").text() === title)!
            expect(group("List rows").get('a[aria-label="Open guide.html"]').attributes("href")).toContain("guide.html")
            expect(group("Images").get('a[aria-label="Open image full size"]').attributes("href")).toBe("/icon-192.png")
            expect(group("Images").find('button[aria-label="Open image full size"]').exists()).toBe(true)
            expect(group("Reader").get('[aria-label="Attachments"] a').attributes("href")).toContain("125-feedbeef-review.txt")
            expect(group("Reader").findAll('[aria-label="Attachments"] a').map(link => link.text())).toEqual(["review.txt"])
            expect(group("Reader").get('[aria-label="Attachments"]').text()).toContain("report.txt")
        } finally {
            wrapper.unmount()
            create.mockRestore()
            revoke.mockRestore()
            vi.unstubAllGlobals()
        }
    })

    it("draws each swatch from its token", () => {
        const wrapper = gallery()
        const swatch = wrapper.get('[data-token="--md-primary-container"]')
        expect(swatch.attributes("style")).toContain("background: var(--md-primary-container)")
    })
})
