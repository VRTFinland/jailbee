import {afterEach, describe, expect, it} from "vitest"
import {enableAutoUnmount, mount} from "@vue/test-utils"
import {createMemoryHistory} from "vue-router"
import {createAppRouter} from "../router"
import GalleryView from "./GalleryView.vue"

enableAutoUnmount(afterEach)

function mountGallery() {
    return mount(GalleryView, {global: {plugins: [createAppRouter(createMemoryHistory())]}})
}

// The gallery is the visual reference of the design system (#167): every
// theme in both display profiles, each showing the colour roles and the type
// scale. Later tickets add the UI primitives to each panel.
const THEMES = ["Light", "Dark", "E-ink"]
const PROFILES = ["normal", "e-ink"]

// Every mount renders the full six-panel gallery; allow for full-suite contention.
describe("GalleryView", {timeout: 30_000}, () => {
    it("shows one panel per theme and display profile", () => {
        const wrapper = mountGallery()
        const names = wrapper.findAll("section[data-palette][aria-label]").map((s) => s.attributes("aria-label"))
        expect(names).toEqual(["JailBee"].flatMap((a) => THEMES.flatMap((t) => PROFILES.map((p) => `${a} palette, ${t} theme, ${p} profile`))))
    })

    it("scopes each panel to its theme and profile", () => {
        const wrapper = mountGallery()
        const panel = wrapper.get('section[aria-label="JailBee palette, Dark theme, e-ink profile"]')
        expect(panel.attributes("data-theme")).toBe("dark")
        expect(panel.attributes("data-profile")).toBe("eink")
    })

    it("names every colour role and type role in each panel", () => {
        const wrapper = mountGallery()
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
        const names = ["visibility", "home", "theme-toggle", "pin", "cpu", "memory", "collapse-content", "expand-content", "edit-square", "lock", "globe", "cards", "active", "all", "chat", "question", "menu", "back", "forward", "delete", "close", "expand", "collapse", "page-up", "page-down",
            "jump", "start", "end", "settings", "add", "remove", "waiting", "working", "idle", "error",
            "running", "stopped", "booting", "autostart", "job", "success", "failure",
            "outbox", "delete-sweep", "open-in-new", "upload", "link", "link-off", "sync", "merge", "download", "alt-route",
            "difference", "fork", "commit", "edit", "key", "smart-toy", "shield", "lock-open", "restart", "history", "article", "content-copy",
            "save", "photo-camera", "dns", "hard-drive", "eject", "hub", "more-horiz", "build", "stethoscope", "data-usage",
            "layers", "group", "notifications", "help", "logout", "keyboard", "deployed-code", "folder-open",
            "call-split", "filter", "refresh", "folder", "code", "child", "mail", "warning", "swap-horiz", "speed"]
        const wrapper = mountGallery()
        for (const panel of wrapper.findAll("section[data-palette][aria-label]")) {
            const icons = panel.findAll('.group').find(group => group.get('.group-title').text() === 'Icons')!.findAll('[role="img"]').map((icon) => icon.attributes("aria-label"))
            expect(icons).toEqual(names)
            for (const name of names) expect(panel.text()).toContain(name)
        }
    })

    it("shows the keycap style in every panel", () => {
        const wrapper = mountGallery()
        for (const panel of wrapper.findAll("section[data-palette][aria-label]")) {
            const keys = panel.findAll('.group').find((group) => group.get('.group-title').text() === 'Keys')!
            expect(keys.findAll('kbd').map((k) => k.text())).toEqual(['Ctrl', 'K', 'Shift', 'Enter'])
        }
    })

    it("shows every primitive in every variant and state in each panel", async () => {
        const wrapper = mountGallery()
        for (const panel of wrapper.findAll("section[data-palette][aria-label]")) {
            const buttonGroup = panel.findAll('.group').find((group) => group.get('.group-title').text() === 'Buttons')!
            const buttons = buttonGroup.findAll('.button')
            expect(buttons.map((b) => [b.attributes("data-variant"), b.attributes("disabled") !== undefined]))
                .toEqual([...["primary", "tonal", "text", "danger", "error"].flatMap((v) => [[v, false], [v, true]]),
                    ["primary", false], ["tonal", false]])
            expect(buttons.slice(-2).map((b) => [b.text(), b.find("svg").exists()]))
                .toEqual([["New container", true], ["Settings", true]])
            const iconButtons = buttonGroup.findAll('.icon-button')
            expect(iconButtons.map((b) => b.attributes("aria-label"))).toEqual(["Menu", "Close", "Discard answers", "Menu (tonal)", "Back to questions (attention)", "Settings (tonal, disabled)", "Settings (disabled)", "Message agent (row target)"])
            const actionGroup = panel.findAll('.group').find((group) => group.get('.group-title').text() === 'Actions')!
            expect(actionGroup.findAll('.icon-button').map((b) => b.attributes('aria-label')))
                .toEqual(['Close selection', 'Close selection', 'Actions for sample'])
            for (const name of ["Discard answers", "Optional note", "Previous (Shift+Enter)", "Next (Enter)"]) {
                expect(panel.findAll('.icon-button').some(button => button.attributes("aria-label") === name)).toBe(true)
            }
            expect(iconButtons[2].attributes("data-variant")).toBe("danger")
            expect(iconButtons[3].attributes("data-variant")).toBe("tonal")
            expect(iconButtons[4].attributes("data-variant")).toBe("attention")
            expect(iconButtons[5].attributes("disabled")).toBeDefined()
            expect(iconButtons[6].attributes("disabled")).toBeDefined()
            const switches = panel.findAll('[role="switch"]').filter(control => !control.element.closest('.notification-fields'))
            expect(switches.map((s) => [s.attributes("aria-checked"), s.attributes("disabled") !== undefined]))
                .toEqual([["true", false], ["false", false], ["true", true], ["false", true], ["false", false]])
            const primitives = panel.findAll('.group').filter(group => group.get('.group-title').text() !== 'Container cards')
            const statusGroups = primitives.filter(group => ["Status chips", "List rows"].includes(group.get('.group-title').text()))
            expect(statusGroups.flatMap(group => group.findAll(".status-chip")).map((c) => c.attributes("data-status"))).toEqual([
                "running", "frozen", "stopped", "booting", "autostart", "job", "failed",
                "waiting", "busy", "idle", "shell", "error", "error", "unknown", "idle", "busy", undefined,
                "running", "frozen", "stopped", "booting", "autostart", "job", "failed", "waiting", "busy", "idle", "shell", "error",
                "stopped", "running", // the action variant, as a button
                "running", "booting", "failed", // the list rows' trailing chips
                "running", "busy", "booting", "job", "waiting", // linked and wrapping rows
                "stopped", // the one-line row
            ])
            expect(panel.findAll('button.status-chip[data-action]').map(c => c.attributes("data-status"))).toEqual(["stopped", "running"])
            expect(panel.text()).toContain("API error: overloaded")
            const rows = primitives.filter(group => group.get('.group-title').text() === 'List rows').flatMap(group => group.findAll(".list-row"))
            const output = panel.get('[data-group="command-output"]')
            expect(output.get('.ui-output-red').text()).toBe('Conflict')
            expect(output.get('.ui-output-bg-blue').text()).toBe('Highlighted output')
            expect(output.get('.ui-output-added').text()).toBe('+new value')
            expect(output.find('[aria-label="Outbox proposals"]').exists()).toBe(false)
            expect(output.text()).toContain('The merge stopped on a conflict. What now?')
            expect(rows.map((r) => r.attributes("aria-current") ?? null)).toEqual(["true", null, null, null, null, null, null, null, null])
            expect(rows.flatMap(row => row.findAll('.icon-button')).map(button => button.attributes('aria-label')))
                .toEqual(['Actions for feat-reader-chrome', 'Actions for dev-ork', 'Actions for the long row'])
            expect(rows[0].find(".status-chip").exists()).toBe(true)
            expect(rows[3].find('[aria-label="Open docs"]').exists()).toBe(true)
            expect(rows[4].find('[role="switch"]').exists()).toBe(true)
            // The linked rows (to the gallery itself: sample names are no real containers).
            expect(rows.filter(r => r.find("a.list-row-link").exists()).map((r) => r.get("a.list-row-link").attributes("href")))
                .toEqual(["/ui?row=dev-ork", "/ui?row=dev-ork-1"])
            expect(rows[5].get(".list-row-body").text()).toContain("Orchestrator · 2 children")
            expect(rows[5].findAll(".list-row-body dt").map((dt) => dt.text())).toEqual(["Sync", "Diff"])
            expect(rows[6].text()).toContain("A long container name that wraps instead of truncating")
            expect(rows[7].get("a.list-row-link").attributes("aria-current")).toBe("true")
            expect(rows[7].get(".list-row-body a").text()).toBe("dev-ork")
            expect(rows[8].classes()).toContain("one-line")
            const pills = panel.findAll('.group').find(group => group.get('.group-title').text() === 'Session pills')!.findAll('.session-pill')
            expect(pills.map(pill => pill.attributes('data-state'))).toEqual(["waiting", "error", "busy", "shell", "idle", "idle", "unknown", "waiting", "idle", "waiting", "busy", undefined])
            expect(pills[5]!.attributes('data-recent')).toBe("true")
            expect(pills[11]!.attributes('aria-label')).toBe('No status')
            expect(pills[9]!.text()).toContain('claude')
            expect(pills[10]!.text()).toContain('codex')
            expect(pills.slice(7, 9).map(pill => pill.get('.session-pill-marker').attributes('data-cache'))).toEqual(["cooling", "cold"])
        }
        // The row's sample switch works, each panel its own.
        const follow = wrapper.findAll('[role="switch"][aria-label="Follow live"]')
        expect(follow).toHaveLength(6)
        await follow[0].trigger("click")
        expect(follow[0].attributes("aria-checked")).toBe("true")
        expect(follow[1].attributes("aria-checked")).toBe("false")
    })

    it("offers overlay triggers and labelled fields in every panel", () => {
        const wrapper = mountGallery()
        for (const panel of wrapper.findAll("section[data-palette][aria-label]")) {
            expect(panel.text()).toContain("Open centred dialog")
            expect(panel.text()).toContain("Open drawer")
            expect(panel.text()).toContain("Container actions")
            const labels = panel.findAll("label").map(label => label.text())
            for (const label of ["Container name", "Invalid name", "Disabled field", "Multiline field", "Theme", "Native preferences", "Disabled select", "Message agent", "a", "b"]) {
                expect(labels).toContain(label)
            }
            expect(panel.text()).not.toContain("Answer summary variants")
        }
    })

    it("offers a discard confirmation sample in every theme and profile", async () => {
        const wrapper = mountGallery()
        for (const panel of wrapper.findAll('section[data-palette][aria-label]')) {
            const group = panel.findAll('.group').find(group => group.get('.group-title').text() === 'Answer discard confirmation')
            expect(group).toBeDefined()
            await group!.get('[aria-label="Discard answers"]').trigger('click')
            expect(group!.get('[aria-label="Keep answers"]').text()).toBe('Keep answers')
            expect(group!.get('[aria-label="Confirm discard answers"]').text()).toBe('Confirm discard answers')
        }
    })

    it("draws each swatch from its token", () => {
        const wrapper = mountGallery()
        const swatch = wrapper.get('[data-token="--md-primary-container"]')
        expect(swatch.attributes("style")).toContain("background: var(--md-primary-container)")
    })
})
