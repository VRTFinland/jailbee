import {config, flushPromises, mount} from '@vue/test-utils'
import {afterEach, beforeEach, describe, expect, it} from 'vitest'
import {createMemoryHistory, createRouter} from 'vue-router'
import {reloadSettings, settings, startSettings, updateSettings} from '../settings'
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
        expect(row.findAll('button')).toHaveLength(4)
        row.get('button').element.focus()
        expect(document.activeElement).toBe(row.get('button').element)
    })
    it('cycles theme and palette immediately and remembers choices', async () => {
        updateSettings({theme: 'auto', palette: 'jailbee'})
        startSettings()
        const wrapper = await open('session')
        for (const [current, next] of [['auto', 'light'], ['light', 'dark'], ['dark', 'auto']] as const) {
            updateSettings({theme: current})
            await flushPromises()
            const button = wrapper.get(`[aria-label="Theme: ${current}. Switch to ${next}"]`)
            expect(button.attributes('title')).toBe(`Theme: ${current}. Switch to ${next}`)
            await button.trigger('click')
            expect(settings.theme).toBe(next)
            reloadSettings()
            expect(settings.theme).toBe(next)
        }
        await wrapper.get('[aria-label="Palette: JailBee. Switch to Blue"]').trigger('click')
        expect(document.documentElement.dataset.palette).toBe('blue')
        reloadSettings()
        expect(settings.palette).toBe('blue')
    })
    it('cycles only light and e-ink under the e-ink profile', async () => {
        updateSettings({theme: 'light', displayProfile: 'eink'})
        const wrapper = await open('session')
        await wrapper.get('[aria-label="Theme: light. Switch to eink"]').trigger('click')
        expect(settings.theme).toBe('eink')
        await flushPromises()
        await wrapper.get('[aria-label="Theme: eink. Switch to light"]').trigger('click')
        expect(settings.theme).toBe('light')
        expect(settings.displayProfile).toBe('eink')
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
})
