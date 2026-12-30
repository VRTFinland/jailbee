import {afterAll, describe, expect, inject, it, vi} from "vitest"
import {flushPromises, mount, type VueWrapper} from "@vue/test-utils"
import {DASHBOARD, Dashboard} from "../dashboard"
import {createMemoryHistory} from "vue-router"
import {createAppRouter} from "../router"
import GalleryView from "./GalleryView.vue"

function mountGallery() {
    return mount(GalleryView, {global: {plugins: [createAppRouter(createMemoryHistory())]}})
}

// The tests that only read the gallery share one, or the worker runs out of memory.
let shared: VueWrapper | undefined
const gallery = () => shared ??= mountGallery()
afterAll(() => shared?.unmount())

// These examples mount the same full gallery as the inventory tests. Run them
// in a separate Vitest file so a fresh jsdom worker bounds per-file heap usage.
describe("GalleryView samples", {timeout: inject("galleryTimeout")}, () => {
    it("opens realistic outbox samples without querying the live dashboard", {timeout: 2 * inject("galleryTimeout")}, async () => {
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
        const wrapper = gallery()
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

    it("shows unknown-window context readings and shell timeline marks in every panel", () => {
        const wrapper = gallery()
        for (const panel of wrapper.findAll('section[data-palette][aria-label]')) {
            const warning = panel.get('[aria-label^="Context 160k, Warn:"]')
            const optimize = panel.get('.context-meter[aria-label^="Context 320k, Optimize:"]')
            expect(warning.text()).toContain('Warn')
            expect(optimize.text()).toContain('Optimize')
            expect(warning.find('.track').exists()).toBe(false)
            expect(optimize.find('.track').exists()).toBe(false)
            expect(panel.find('rect[data-state="shell"]').exists()).toBe(true)
            expect(panel.text()).toContain('Token rate: 1500 tok/s')
        }
    })

    it("shows a child's orchestration state and runner on its menu row in every panel", () => {
        const wrapper = gallery()
        for (const panel of wrapper.findAll('section[data-palette][aria-label]')) {
            const group = panel.findAll('.group').find(group => group.get('.group-title').text() === 'Container cards')!
            expect(group.get('.container-menu-row').text()).toContain('State: working · Runner: codex/opus')
        }
    })


})
