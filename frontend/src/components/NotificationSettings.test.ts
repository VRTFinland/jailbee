import {flushPromises, mount} from '@vue/test-utils'
import {afterEach, beforeEach, expect, it, vi} from 'vitest'
import SettingsPanel from './SettingsPanel.vue'
import {DASHBOARD, Dashboard} from '../dashboard'

beforeEach(() => {
    vi.stubGlobal('isSecureContext', true)
    vi.stubGlobal('Notification', {permission: 'default', requestPermission: vi.fn(async () => 'granted')})
    vi.stubGlobal('fetch', vi.fn(async (url: string, init?: RequestInit) => new Response(JSON.stringify(url === '/api/session/notifications'
        ? init?.body ? JSON.parse(init.body as string) : {toast_types: ['questions', 'waiting', 'action_failed', 'agent'], browser_enabled: false, enabled_types: ['waiting', 'questions', 'agent', 'child', 'action_failed']}
        : {device_name: 'Reader'}), {status: 200})))
})
afterEach(() => {vi.unstubAllGlobals(); vi.restoreAllMocks()})
function panel() {
    const dashboard = new Dashboard(() => ({start() {}, stop() {}, send() {}}))
    const wrapper = mount(SettingsPanel, {global: {provide: {[DASHBOARD]: dashboard}}})
    return {dashboard, wrapper}
}
it('loads per-login choices and requests permission only when enabling, then saves to the server', async () => {
    const {wrapper} = panel()
    await flushPromises()
    expect(wrapper.get('[aria-label="Browser notifications"]').attributes('aria-checked')).toBe('false')
    expect(wrapper.get('[aria-label="Successful actions Desktop"]').attributes('aria-checked')).toBe('false')
    expect(wrapper.get('[aria-label="Agent waiting Desktop"]').attributes('aria-checked')).toBe('true')
    expect(wrapper.get('[aria-label="Prompt cache cooling Desktop"]').attributes('aria-checked')).toBe('false')
    expect(Notification.requestPermission).not.toHaveBeenCalled()
    await wrapper.get('[aria-label="Browser notifications"]').trigger('click')
    await flushPromises()
    expect(Notification.requestPermission).toHaveBeenCalledOnce()
    expect(wrapper.get('[aria-label="Browser notifications"]').attributes('aria-checked')).toBe('true')
    await wrapper.get('[aria-label="Successful actions Desktop"]').trigger('click')
    await flushPromises()
    const puts = vi.mocked(fetch).mock.calls.filter(([, init]) => init?.method === 'PUT')
    expect(puts.at(-1)?.[0]).toBe('/api/session/notifications')
    expect(JSON.parse(puts.at(-1)![1]!.body as string)).toEqual({toast_types: ['questions', 'waiting', 'action_failed', 'agent'], browser_enabled: true, enabled_types: ['waiting', 'questions', 'agent', 'child', 'action_failed', 'action_succeeded']})
    wrapper.unmount()
})
it('keeps toast controls usable outside a secure context', async () => {
    vi.stubGlobal('isSecureContext', false)
    const {wrapper} = panel()
    await flushPromises()
    const section = wrapper.findAll('fieldset').find(field => field.find('legend').text() === 'Notifications')!
    expect(section.text()).toContain('Needs HTTPS or localhost')
    expect(section.get('[aria-label="Agent messages Toast"]').attributes('disabled')).toBeUndefined()
    expect(section.get('[aria-label="Agent messages Desktop"]').attributes('disabled')).toBeDefined()
    expect(section.get('a').attributes('href')).toBe('https://jailbee.gisgro.io/docs/web-dashboard/#behind-a-reverse-proxy')
    expect(Notification.requestPermission).not.toHaveBeenCalled()
    wrapper.unmount()
})
it('explains denied permission and does not falsely enable notifications', async () => {
    vi.mocked(Notification.requestPermission).mockResolvedValue('denied')
    const {wrapper} = panel()
    await flushPromises()
    await wrapper.get('[aria-label="Browser notifications"]').trigger('click')
    await flushPromises()
    expect(wrapper.text()).toContain('Notification permission was not granted')
    expect(wrapper.get('[aria-label="Browser notifications"]').attributes('aria-checked')).toBe('false')
    expect(vi.mocked(fetch).mock.calls.some(([, init]) => init?.method === 'PUT')).toBe(false)
    wrapper.unmount()
})
it('explains home screen installation in non-standalone iOS Safari settings', async () => {
    vi.stubGlobal('navigator', {userAgent: 'Mozilla/5.0 (iPhone) Version/17.0 Mobile/15E148 Safari/604.1', maxTouchPoints: 5})
    vi.stubGlobal('matchMedia', () => ({matches: false}))
    const {wrapper} = panel()
    await flushPromises()
    expect(wrapper.text()).toContain('install JailBee to your home screen')
    wrapper.unmount()
})
it('does not show the installation hint on other platforms', async () => {
    const {wrapper} = panel()
    await flushPromises()
    expect(wrapper.text()).not.toContain('install JailBee to your home screen')
    wrapper.unmount()
})
it('turning notifications off removes the server subscription and unsubscribes the browser', async () => {
    vi.stubGlobal('Notification', {permission: 'granted', requestPermission: vi.fn()})
    vi.stubGlobal('PushManager', class {})
    const unsubscribe = vi.fn(async () => true)
    const getSubscription = vi.fn(async () => ({unsubscribe}))
    Object.defineProperty(navigator, 'serviceWorker', {configurable: true, value: {register: vi.fn(async () => ({pushManager: {getSubscription}}))}})
    vi.mocked(fetch).mockImplementation(async (url, init) => new Response(JSON.stringify(
        url === '/api/session/notifications' ? (init?.body ? JSON.parse(init.body as string) : {toast_types: ['questions', 'waiting', 'action_failed', 'agent'], browser_enabled: true, enabled_types: ['waiting']})
            : url === '/api/push/subscription' ? {subscribed: false} : {device_name: 'Reader'}), {status: 200}))
    const {wrapper} = panel()
    await flushPromises()
    await wrapper.get('[aria-label="Browser notifications"]').trigger('click')
    await flushPromises()
    const calls = vi.mocked(fetch).mock.calls.map(([url, init]) => `${init?.method ?? 'GET'} ${url}`)
    expect(calls).toContain('DELETE /api/push/subscription')
    expect(unsubscribe).toHaveBeenCalledOnce()
    expect(wrapper.get('[aria-label="Browser notifications"]').attributes('aria-checked')).toBe('false')
    wrapper.unmount()
})
it('shows save errors without changing the stored choices', async () => {
    const {wrapper} = panel()
    await flushPromises()
    vi.mocked(fetch).mockResolvedValue(new Response('unavailable', {status: 503}))
    await wrapper.get('[aria-label="Successful actions Toast"]').trigger('click')
    await flushPromises()
    expect(wrapper.get('[aria-label="Successful actions Toast"]').attributes('aria-checked')).toBe('false')
    expect(wrapper.text()).toContain('Notification settings could not be saved')
    wrapper.unmount()
})
