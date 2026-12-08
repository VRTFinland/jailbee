import {describe, expect, it, vi} from "vitest"
import {enableAutoUnmount, flushPromises, mount} from "@vue/test-utils"
import {DASHBOARD, Dashboard} from "../dashboard"
import {afterEach} from "vitest"
enableAutoUnmount(afterEach)
import {createMemoryHistory} from "vue-router"
import {createAppRouter} from "../router"
import GalleryView from "./GalleryView.vue"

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
    it("opens realistic outbox samples without querying the live dashboard", {timeout: 60_000}, async () => {
        const send = vi.fn()
        const dashboard = new Dashboard(handlers => {
            handlers.onConnectionChange?.(true)
            return {start() {}, stop() {}, send}
        })
        dashboard.start()
        const wrapper = mount(GalleryView, {global: {plugins: [createAppRouter(createMemoryHistory())], provide: {[DASHBOARD as symbol]: dashboard}}, attachTo: document.body})
        try {
            for (const panel of [wrapper.findAll('section[data-palette][aria-label]')[0]!, wrapper.findAll('section[data-palette][aria-label]')[3]!]) {
                for (const [state, expected] of [['pending', 'applied 1/2'], ['sent', 'Uncertain'], ['preview', 'frontend/src/components/ui/Dialog.vue:42']]) {
                    const button = panel.findAll('button').find(item => item.text() === `Open Outbox ${state}`)!
                    await button.trigger('click')
                    await flushPromises()
                    const dialog = document.querySelector('[role="dialog"]')!
                    expect(dialog.textContent).toContain(expected)
                    if (state === 'pending') {
                        for (const text of ['PR', 'ISS', 'failed', 'uncertain']) expect(dialog.textContent).toContain(text)
                    }
                    if (state === 'sent') expect(dialog.querySelector('[aria-label="Container destroyed or recreated"]')).not.toBeNull()
                    ;(dialog.querySelector('button[aria-label="Close Outbox"]') as HTMLButtonElement).click()
                    await flushPromises()
                }
            }
            expect(send).not.toHaveBeenCalled()
        } finally { wrapper.unmount(); dashboard.stop() }
    })

    it("shows sample details without a side panel or live query", async () => {
        const send = vi.fn()
        const dashboard = new Dashboard(handlers => {
            handlers.onConnectionChange?.(true)
            return {start() {}, stop() {}, send}
        })
        dashboard.start()
        const wrapper = mount(GalleryView, {global: {
            plugins: [createAppRouter(createMemoryHistory())],
            provide: {[DASHBOARD as symbol]: dashboard},
        }})
        try {
            for (const panel of wrapper.findAll('section[data-palette][aria-label]')) {
                const details = panel.findAll('.group').find(group => group.get('.group-title').text() === 'Container details')!
                expect(details.text()).toContain('Review the migration')
                expect(details.text()).toContain('CPU')
                expect(details.text()).toContain('MEM')
                expect(details.text()).not.toContain('Open side panel')
                expect(details.text()).not.toContain('Open container')
            }
            expect(wrapper.find('[data-container-panel]').exists()).toBe(false)
            expect(send).not.toHaveBeenCalled()
        } finally { wrapper.unmount(); dashboard.stop() }
    })

    it("shows ready, busy and failed send controls under every theme and profile", () => {
        const wrapper = mountGallery()
        for (const panel of wrapper.findAll('section[data-palette][aria-label]')) {
            expect(panel.get('button[aria-label="Send answers sample"]').attributes('disabled')).toBeUndefined()
            expect(panel.get('button[aria-label="Sending answers sample: Sending…"]').attributes('aria-busy')).toBe('true')
            expect(panel.find('button[aria-label="Sending answers sample: Sending…"] .spinner').exists()).toBe(true)
            expect(panel.find('button[aria-label="Sending message sample: Waiting for transcript"] .spinner').exists()).toBe(true)
            for (const label of ['Retry answers sample', 'Retry message sample']) {
                const button = panel.get(`button[aria-label="${label}"]`)
                const tooltip = panel.get(`[id="${button.attributes('aria-describedby')}"]`)
                expect(tooltip.text()).toBe('Agent terminal is busy')
            }
        }
    })

    it("shows unknown-window warning levels and shell timeline marks in every panel", () => {
        const wrapper = mountGallery()
        for (const panel of wrapper.findAll('section[data-palette][aria-label]')) {
            const warning = panel.get('[aria-label="Context 160k, warn"]')
            const high = panel.get('[aria-label="Context 320k, high"]')
            expect(warning.text()).toContain('Warn')
            expect(high.text()).toContain('High')
            expect(warning.find('.track').exists()).toBe(false)
            expect(high.find('.track').exists()).toBe(false)
            expect(panel.find('rect[data-state="shell"]').exists()).toBe(true)
            expect(panel.text()).toContain('Token rate: 1500 tok/s')
        }
    })

    it("shows compact child orchestration state and runner in every panel", () => {
        const wrapper = mountGallery()
        for (const panel of wrapper.findAll('section[data-palette][aria-label]')) {
            const group = panel.findAll('.group').find(group => group.get('.group-title').text() === 'Container cards')!
            expect(group.get('li.compact').text()).toContain('State: working · Runner: codex/opus')
        }
    })

    it("shows pending, validation-error and refused action samples in every panel", () => {
        const wrapper = mountGallery()
        for (const panel of wrapper.findAll('section[data-palette][aria-label]')) {
            const pending = panel.findAll('form').find(form => form.text().includes('Waiting for answer acceptance'))!
            expect(pending).toBeDefined()
            expect(pending.get('fieldset').attributes('disabled')).toBeDefined()
            expect(pending.get('button[type="submit"]').attributes('disabled')).toBeDefined()
            expect(panel.get('[role="alert"]').text()).toBe('Enter a valid container name')
            const refused = panel.get('article[aria-label="stop sample-refused"]')
            expect(refused.text()).toContain('Command refused by remote policy')
            expect(refused.find('button[aria-label="Dismiss stop sample-refused"]').exists()).toBe(true)
        }
    })

    it("shows real deferred opt-in and reviewed included answers in every panel", async () => {
        const wrapper = mountGallery()
        await flushPromises()
        for (const panel of wrapper.findAll('section[data-palette][aria-label]')) {
            const group = panel.findAll('.group').find(g => g.get('.group-title').text() === 'Reader')!
            const incoming = group.get('[data-incoming-composer]')
            expect(incoming.get('[aria-label="Back to questions (1)"]').attributes('data-variant')).toBe('attention')
            expect(incoming.text()).toContain('+ add answers to 1 question')
            const reviewed = group.get('[data-incoming-composer][data-reviewed]')
            expect(reviewed.text()).toContain('+ answers to 1 question')
            expect(reviewed.get('[aria-label="Back to questions (1)"]').attributes('data-variant')).toBe('tonal')
            expect(incoming.get<HTMLTextAreaElement>('.composer-controls textarea').element.value).toBe('An in-progress message while questions arrive.')
        }
    })

    it("shows real file readers with syntax-highlighted source and markdown in every panel", async () => {
        const wrapper = mountGallery()
        await flushPromises()
        for (const panel of wrapper.findAll('section[data-palette][aria-label]')) {
            const group = panel.findAll('.group').find(g => g.get('.group-title').text() === 'File reader')!
            expect(group).toBeDefined()
            expect(group.findAll('.file-reader')).toHaveLength(2)
            expect(group.get('[data-line="2"] code').text()).toContain('return')
            expect(group.get('[data-line="2"] .k').text()).toBe('return')
            expect(group.get('.markdown').text()).toContain('Readable file')
        }
    })

    it("uses the real commit reviewer in every theme with independent deferred controls", async () => {
        const wrapper = mountGallery()
        const ids: string[] = []
        for (const panel of wrapper.findAll('section[data-palette][aria-label]')) {
            const group = panel.findAll('.group').find(g => g.get('.group-title').text() === 'Commit review')!
            expect(group.find('.commit-review').exists()).toBe(true)
            expect(group.text()).toContain('Binary file')
            expect(group.text()).toContain('-old_value = False')
            expect(group.text()).toContain('+new_value = True')
            const button = group.get('button[aria-expanded="false"]')
            await button.trigger('click')
            await flushPromises()
            expect(group.text()).toContain('+Loaded on demand')
            for (const diff of group.findAll('.diff')) ids.push(diff.attributes('id')!)
        }
        expect(new Set(ids).size).toBe(ids.length)
    })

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
