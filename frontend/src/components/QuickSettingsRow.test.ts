import {config, flushPromises, mount} from '@vue/test-utils'
import {afterEach, beforeEach, describe, expect, it, vi} from 'vitest'
import {createMemoryHistory, createRouter} from 'vue-router'
import {reloadSettings, settings, updateSettings} from '../settings'
import QuickSettings from './QuickSettings.vue'

config.global.stubs.DialogPortal = {template: '<slot />'}
const mounted: {unmount(): void}[] = []
beforeEach(() => { localStorage.clear(); reloadSettings() })
afterEach(() => { mounted.splice(0).forEach(wrapper => wrapper.unmount()); localStorage.clear(); reloadSettings() })
async function open(context: 'containers' | 'session' | null) {
    const router = createRouter({history: createMemoryHistory(), routes: [{path: '/', component: {template: '<div />'}}]})
    await router.push('/')
    const wrapper = mount(QuickSettings, {props: {context}, attachTo: document.body, global: {plugins: [router]}})
    mounted.push(wrapper)
    await wrapper.get('[aria-label="Quick settings"]').trigger('click')
    await flushPromises()
    return wrapper
}

describe('quick settings row', () => {
    it.each(['containers', 'session', null] as const)('starts the %s menu with keyboard-reachable controls', async context => {
        const wrapper = await open(context)
        const row = wrapper.get('[role="group"][aria-label="Display shortcuts"]')
        expect(wrapper.get('.quick-panel').element.querySelector('.menu-row')).toBe(row.element)
        expect(row.findAll('button')).toHaveLength(3)
        row.get('button').element.focus()
        expect(document.activeElement).toBe(row.get('button').element)
    })
    it('toggles dark and light in one tap from any state (auto is dark when the system reports none) and remembers it', async () => {
        const wrapper = await open('session')
        for (const [current, next] of [['light', 'dark'], ['dark', 'light'], ['auto', 'light']] as const) {
            updateSettings({theme: current})
            await flushPromises()
            const button = wrapper.get(`[aria-label="Theme: ${current}. Switch to ${next}"]`)
            await button.trigger('click')
            expect(settings.theme).toBe(next)
            reloadSettings()
            expect(settings.theme).toBe(next)
        }
        expect(wrapper.find('[aria-label^="Palette"]').exists()).toBe(false)
    })
    it('toggles auto to the opposite of a light system scheme', async () => {
        vi.stubGlobal('matchMedia', (query: string) => ({matches: query.includes('light'), media: query, addEventListener: () => {}, removeEventListener: () => {}}))
        updateSettings({theme: 'auto'})
        const wrapper = await open('session')
        await wrapper.get('[aria-label="Theme: auto. Switch to dark"]').trigger('click')
        expect(settings.theme).toBe('dark')
        vi.unstubAllGlobals()
    })
    it('hides the theme button under the e-ink profile and e-ink theme', async () => {
        updateSettings({theme: 'light', displayProfile: 'eink'})
        const wrapper = await open('session')
        expect(wrapper.find('[aria-label^="Theme:"]').exists()).toBe(false)
        expect(wrapper.get('[role="group"][aria-label="Display shortcuts"]').findAll('button')).toHaveLength(2)
        updateSettings({theme: 'eink'})
        await flushPromises()
        expect(wrapper.find('[aria-label^="Theme:"]').exists()).toBe(false)
    })
    it('steps interface scale within the supported limits', async () => {
        updateSettings({interfaceScale: 80})
        const wrapper = await open(null)
        expect(wrapper.get('[aria-label="Interface scale: 80%. Decrease scale"]').attributes('disabled')).toBeDefined()
        await wrapper.get('[aria-label="Interface scale: 80%. Increase scale"]').trigger('click')
        expect(settings.interfaceScale).toBe(90)
        reloadSettings()
        expect(settings.interfaceScale).toBe(90)
        updateSettings({interfaceScale: 120})
        await flushPromises()
        expect(wrapper.get('[aria-label="Interface scale: 120%. Increase scale"]').attributes('disabled')).toBeDefined()
    })
    it('changes the content width live from the quick settings', async () => {
        const wrapper = await open('session')
        const group = wrapper.get('[role="group"][aria-label="Content width"]')
        expect(group.findAll('button').map(b => b.text())).toEqual(['Narrow', 'Medium', 'Wide', 'Full'])
        expect(group.get('[aria-pressed="true"]').text()).toBe('Narrow')
        await group.findAll('button')[2]!.trigger('click')
        expect(settings.contentWidth).toBe('wide')
        expect(group.get('[aria-pressed="true"]').text()).toBe('Wide')
        reloadSettings()
        expect(settings.contentWidth).toBe('wide')
    })
})
