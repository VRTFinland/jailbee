import {afterEach, describe, expect, it, vi} from "vitest"
import {enableAutoUnmount, flushPromises, mount} from "@vue/test-utils"
import {DASHBOARD, Dashboard} from "../dashboard"
import {createMemoryHistory} from "vue-router"
import {createAppRouter} from "../router"
import GalleryView from "./GalleryView.vue"

enableAutoUnmount(afterEach)

function mountGallery() {
    return mount(GalleryView, {global: {plugins: [createAppRouter(createMemoryHistory())]}})
}

// These examples mount the same full gallery as the inventory tests. Run them
// in a separate Vitest file so a fresh jsdom worker bounds per-file heap usage.
describe("GalleryView samples", {timeout: 30_000}, () => {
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
})
