import {flushPromises, mount} from '@vue/test-utils'
import {expect, it} from 'vitest'
import {createMemoryHistory, createRouter} from 'vue-router'
import {Dashboard, DASHBOARD} from '../dashboard'
import ActionToasts from './ActionToasts.vue'
import * as feedback from '../menuFeedback'

it('shows neutral action information without labelling it unavailable', async () => {
    const dashboard = new Dashboard(() => ({start() {}, stop() {}, send() {}}))
    const router = createRouter({history: createMemoryHistory(), routes: [{path: '/', component: {template: '<div />'}}]})
    await router.push('/')
    const wrapper = mount(ActionToasts, {global: {plugins: [router], provide: {[DASHBOARD]: dashboard}}})
    try {
        expect(typeof (feedback as Record<string, unknown>).showInfo).toBe('function')
        ;(feedback as unknown as {showInfo: (text: string) => void}).showInfo('Restart finished.')
        await flushPromises()
        const region = wrapper.get('[aria-label="Action feedback"]')
        expect(region.text()).toContain('Restart finished.')
        expect(region.text()).not.toContain('Unavailable action')
        expect(dashboard.state.actionNotice).toBeFalsy()
        await wrapper.get('button[aria-label="Close notification"]').trigger('click')
    } finally { wrapper.unmount() }
})

it('shows action refusals visibly in the shared toast stack', async () => {
    const dashboard = new Dashboard(() => ({start() {}, stop() {}, send() {}}))
    const router = createRouter({history: createMemoryHistory(), routes: [{path: '/', component: {template: '<div />'}}]})
    await router.push('/')
    const wrapper = mount(ActionToasts, {global: {plugins: [router], provide: {[DASHBOARD]: dashboard}}})
    dashboard.reportActionNotice('Actions are unavailable.')
    await flushPromises()
    expect(wrapper.get('[aria-label="Action feedback"]').text()).toContain('Actions are unavailable.')
    await wrapper.get('button[aria-label="Close notification"]').trigger('click')
    wrapper.unmount()
})

it('keeps a polite status region mounted before and after attention arrives', async () => {
    const dashboard = new Dashboard(() => ({start() {}, stop() {}, send() {}}))
    const router = createRouter({history: createMemoryHistory(), routes: [{path: '/', component: {template: '<div />'}}]})
    await router.push('/')
    const wrapper = mount(ActionToasts, {global: {plugins: [router], provide: {[DASHBOARD]: dashboard}}})
    try {
        const region = wrapper.get('[role="status"][aria-live="polite"]')
        expect(region.text()).toBe('')
        dashboard.addNotificationToast({key: 'attention', type: 'agent', container: 'alpha-main', session: null, prefix: 'alpha', agent: null, source: null, repo_root: null, title: 'alpha/main needs attention', body: 'Please review', created_at: '2026-12-03T00:00:00Z', resolved: false}, 'alpha/main needs attention')
        await flushPromises()
        expect(region.text()).toContain('alpha/main needs attention')
        expect(region.text()).toContain('Please review')
        expect(region.find('time').exists()).toBe(false)
        expect(region.text()).not.toContain('ago')
        expect(region.text()).not.toContain('12/3/2026')
        dashboard.dismissToast(dashboard.state.toasts[0]!.entryId)
        await flushPromises()
        expect(region.text()).toBe('')
    } finally { wrapper.unmount() }
})
