import {afterEach, describe, expect, inject, it} from "vitest"
import {enableAutoUnmount, flushPromises, mount} from "@vue/test-utils"
import {createMemoryHistory} from "vue-router"
import {createAppRouter} from "../router"
import GalleryView from "./GalleryView.vue"

enableAutoUnmount(afterEach)

function mountGallery() {
    return mount(GalleryView, {global: {plugins: [createAppRouter(createMemoryHistory())]}})
}

describe("GalleryView reader and action samples", {timeout: inject("galleryTimeout")}, () => {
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
        const root: Element = wrapper.element
        const panels = root.querySelectorAll('section[data-palette][aria-label]')
        expect(panels.length).toBeGreaterThan(0)
        for (const panel of panels) {
            const incoming = panel.querySelector<HTMLElement>('[data-incoming-composer]:not([data-reviewed])')
            const reviewed = panel.querySelector<HTMLElement>('[data-incoming-composer][data-reviewed]')
            expect(incoming).not.toBeNull()
            expect(reviewed).not.toBeNull()
            expect(incoming!.querySelector('[aria-label="Back to questions (1)"]')?.getAttribute('data-variant')).toBe('attention')
            expect(incoming!.textContent).toContain('+ add answers to 1 question')
            expect(reviewed!.textContent).toContain('+ answers to 1 question')
            expect(reviewed!.querySelector('[aria-label="Back to questions (1)"]')?.getAttribute('data-variant')).toBe('tonal')
            expect(incoming!.querySelector<HTMLTextAreaElement>('.composer-controls textarea')?.value).toBe('An in-progress message while questions arrive.')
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
