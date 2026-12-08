import {flushPromises, mount} from '@vue/test-utils'
import {expect, it, vi} from 'vitest'
import {createMemoryHistory, createRouter} from 'vue-router'
import {Dashboard, DASHBOARD} from '../dashboard'
import ActionToasts from './ActionToasts.vue'
import * as feedback from '../menuFeedback'
import {updateSettings} from '../settings'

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

it('shows unavailable feedback even with all toast types disabled', async () => {
    const dashboard = new Dashboard(() => ({start() {}, stop() {}, send() {}}))
    const router = createRouter({history: createMemoryHistory(), routes: [{path: '/', component: {template: '<div />'}}]})
    await router.push('/')
    dashboard.state.notificationSettings = {browser_enabled: false, enabled_types: [], toast_types: []}
    const wrapper = mount(ActionToasts, {global: {plugins: [router], provide: {[DASHBOARD]: dashboard}}})
    try {
        feedback.showUnavailable('Unavailable hint')
        await flushPromises()
        expect(wrapper.text()).toContain('Unavailable hint')
    } finally { wrapper.unmount(); feedback.menuFeedback.value = '' }
})

it.each(['mouse', 'pen'])('expires feedback after ten seconds, pausing for %s and focus together', async pointerType => {
    vi.useFakeTimers()
    const dashboard = new Dashboard(() => ({start() {}, stop() {}, send() {}}))
    const router = createRouter({history: createMemoryHistory(), routes: [{path: '/', component: {template: '<div />'}}]})
    await router.push('/')
    const wrapper = mount(ActionToasts, {global: {plugins: [router], provide: {[DASHBOARD]: dashboard}}})
    try {
        dashboard.reportActionNotice('Actions are unavailable.')
        await wrapper.vm.$nextTick()
        const toast = wrapper.get('.toast')
        vi.advanceTimersByTime(2000)
        await toast.trigger('pointerenter', {pointerType})
        await toast.trigger('focusin')
        vi.advanceTimersByTime(60000)
        await toast.trigger('pointerleave', {pointerType})
        vi.advanceTimersByTime(60000)
        expect(wrapper.text()).toContain('Actions are unavailable.')
        await toast.trigger('focusout', {relatedTarget: null})
        vi.advanceTimersByTime(7999)
        await wrapper.vm.$nextTick()
        expect(wrapper.text()).toContain('Actions are unavailable.')
        vi.advanceTimersByTime(1)
        await wrapper.vm.$nextTick()
        expect(wrapper.text()).not.toContain('Actions are unavailable.')
    } finally { wrapper.unmount(); vi.useRealTimers() }
})

it('expires after a touch pointer and compatibility mouse enter', async () => {
    vi.useFakeTimers()
    const dashboard = new Dashboard(() => ({start() {}, stop() {}, send() {}}))
    const router = createRouter({history: createMemoryHistory(), routes: [{path: '/', component: {template: '<div />'}}]})
    await router.push('/')
    const wrapper = mount(ActionToasts, {global: {plugins: [router], provide: {[DASHBOARD]: dashboard}}})
    try {
        feedback.showUnavailable('Touch hint')
        await wrapper.vm.$nextTick()
        const toast = wrapper.get('.toast')
        await toast.trigger('pointerenter', {pointerType: 'touch'})
        await toast.trigger('mouseenter')
        vi.advanceTimersByTime(10000)
        await wrapper.vm.$nextTick()
        expect(wrapper.text()).not.toContain('Touch hint')
    } finally { wrapper.unmount(); feedback.menuFeedback.value = ''; vi.useRealTimers() }
})

it.each(['questions', 'waiting', 'action_failed', 'agent', 'child', 'cache_cooling', 'action_succeeded'] as const)('expires %s notifications without deleting their history', async type => {
    vi.useFakeTimers()
    const dashboard = new Dashboard(() => ({start() {}, stop() {}, send() {}}))
    const router = createRouter({history: createMemoryHistory(), routes: [{path: '/', component: {template: '<div />'}}]})
    await router.push('/')
    const wrapper = mount(ActionToasts, {global: {plugins: [router], provide: {[DASHBOARD]: dashboard}}})
    try {
        const notice = {key: type, type, container: 'alpha', session: null, prefix: 'alpha', agent: null, source: null, repo_root: null, title: 'Notice', body: 'Details', created_at: '2026-12-03T00:00:00Z', resolved: false}
        dashboard.state.notificationSettings = {browser_enabled: false, enabled_types: [], toast_types: [type]}
        dashboard.state.notifications = [notice]
        dashboard.addNotificationToast(notice, notice.title)
        await wrapper.vm.$nextTick()
        expect(wrapper.text()).toContain('Notice')
        vi.advanceTimersByTime(10000)
        await wrapper.vm.$nextTick()
        expect(wrapper.text()).not.toContain('Notice')
        expect(dashboard.state.notifications).toEqual([notice])
        dashboard.addNotificationToast(notice, notice.title)
        expect(dashboard.state.toasts).toEqual([])
    } finally { wrapper.unmount(); vi.useRealTimers() }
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

it.each([[5, 5000], [20, 20000]] as const)('keeps toasts for the %s s Toast duration setting', async (seconds, ms) => {
    vi.useFakeTimers()
    updateSettings({toastDuration: seconds})
    const dashboard = new Dashboard(() => ({start() {}, stop() {}, send() {}}))
    const router = createRouter({history: createMemoryHistory(), routes: [{path: '/', component: {template: '<div />'}}]})
    await router.push('/')
    const wrapper = mount(ActionToasts, {global: {plugins: [router], provide: {[DASHBOARD]: dashboard}}})
    try {
        feedback.showUnavailable('Unavailable hint')
        await flushPromises()
        vi.advanceTimersByTime(ms - 1)
        await flushPromises()
        expect(wrapper.text()).toContain('Unavailable hint')
        vi.advanceTimersByTime(1)
        await flushPromises()
        expect(wrapper.text()).not.toContain('Unavailable hint')
    } finally { wrapper.unmount(); feedback.menuFeedback.value = ''; updateSettings({toastDuration: 10}); vi.useRealTimers() }
})

it('keeps toasts until dismissed with that setting', async () => {
    vi.useFakeTimers()
    updateSettings({toastDuration: 'until-dismissed'})
    const dashboard = new Dashboard(() => ({start() {}, stop() {}, send() {}}))
    const router = createRouter({history: createMemoryHistory(), routes: [{path: '/', component: {template: '<div />'}}]})
    await router.push('/')
    const wrapper = mount(ActionToasts, {global: {plugins: [router], provide: {[DASHBOARD]: dashboard}}})
    try {
        feedback.showUnavailable('Unavailable hint')
        await flushPromises()
        vi.advanceTimersByTime(24 * 3600 * 1000)
        await flushPromises()
        expect(wrapper.text()).toContain('Unavailable hint')
    } finally { wrapper.unmount(); feedback.menuFeedback.value = ''; updateSettings({toastDuration: 10}); vi.useRealTimers() }
})
