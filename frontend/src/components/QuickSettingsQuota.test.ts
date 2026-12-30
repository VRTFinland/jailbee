import {config, flushPromises, mount} from '@vue/test-utils'
import {describe, expect, it, vi} from 'vitest'
import {createMemoryHistory, createRouter} from 'vue-router'
import QuickSettings from './QuickSettings.vue'
import {DASHBOARD, Dashboard} from '../dashboard'
import type {FrontPageView, QuotaRow} from '../protocol'

config.global.stubs.DialogPortal = {template: '<slot />'}
const quota = (agent: string, account: string, percent: number): QuotaRow => ({agent, account, display_label: account, group: null, repos: ['repo'], containers: ['box'], observed_at: '2026-01-01T00:00:00Z', windows: [{name: 'five_hour', used_percentage: percent, resets_at: '2099-01-01T00:00:00Z'}]})

describe('quick settings quota', () => {
    it('shows only the agent for a single login and distinguishes multiple logins of that agent', async () => {
        const dashboard = new Dashboard(() => ({start() {}, stop() {}, send() {}}))
        const claude = quota('claude', 'primary', 42)
        const codex = quota('codex', 'work', 8)
        dashboard.state.view = {seq: 1, gathered_at: '', stale: false, stale_reason: null, columns: [], repos: [], quota: [claude, codex]} as FrontPageView
        const router = createRouter({history: createMemoryHistory(), routes: [{path: '/', component: {template: '<div />'}}]})
        await router.push('/')
        const wrapper = mount(QuickSettings, {attachTo: document.body, global: {plugins: [router], provide: {[DASHBOARD]: dashboard}}})
        try {
            await wrapper.get('button.quick-trigger').trigger('click')
            await flushPromises()
            const group = document.querySelector('[aria-label="Quota"]')!
            const accountLabels = () => [...group.querySelectorAll('[title="primary"], [title="backup"], [title="work"]')].map(label => label.textContent)
            expect(accountLabels()).toEqual([])
            dashboard.state.view!.quota = [claude, quota('claude', 'backup', 51), codex]
            await flushPromises()
            expect(accountLabels()).toEqual(['primary', 'backup'])
        } finally { wrapper.unmount() }
    })
    it('requests quota only when the menu opens', async () => {
        const dashboard = new Dashboard(() => ({start() {}, stop() {}, send() {}}))
        const request = vi.spyOn(dashboard, 'actionView').mockImplementation((_view, _name, receive) => {
            receive({type: 'action_view', v: 46, request_id: 'quota', rows: [quota('codex', 'fresh', 42)] as never, error: null, add: null})
            return () => {}
        })
        dashboard.state.view = {seq: 1, gathered_at: '', stale: false, stale_reason: null, columns: [], repos: [], quota: []} as FrontPageView
        const router = createRouter({history: createMemoryHistory(), routes: [{path: '/', component: {template: '<div />'}}]})
        await router.push('/')
        const wrapper = mount(QuickSettings, {attachTo: document.body, props: {context: 'container', container: 'box'}, global: {plugins: [router], provide: {[DASHBOARD]: dashboard}}})
        try {
            expect(request).not.toHaveBeenCalled()
            await wrapper.get('button.quick-trigger').trigger('click')
            await flushPromises()
            expect(request).toHaveBeenCalledWith('quota', undefined, expect.any(Function))
            expect(document.querySelector('[aria-label="Quota for codex fresh"]')).not.toBeNull()
        } finally { wrapper.unmount() }
    })
    it('schedules expiry only for a current warning and cancels it on removal', async () => {
        vi.useFakeTimers()
        const dashboard = new Dashboard(() => ({start() {}, stop() {}, send() {}}))
        dashboard.state.view = {seq: 1, gathered_at: '', stale: false, stale_reason: null, columns: [], repos: [], quota: []} as FrontPageView
        const router = createRouter({history: createMemoryHistory(), routes: [{path: '/', component: {template: '<div />'}}]})
        await router.push('/')
        const wrapper = mount(QuickSettings, {props: {context: 'container', container: 'box'}, global: {plugins: [router], provide: {[DASHBOARD]: dashboard}}})
        try {
            expect(vi.getTimerCount()).toBe(0)
            const row = quota('claude', 'work', 90)
            row.windows[0]!.resets_at = new Date(Date.now() + 2000).toISOString()
            dashboard.state.view!.quota = [row]
            await wrapper.vm.$nextTick()
            expect(wrapper.get('button.quick-trigger').attributes('aria-label')).toContain('90%')
            expect(vi.getTimerCount()).toBe(1)
            await vi.advanceTimersByTimeAsync(2000)
            expect(wrapper.get('button.quick-trigger').attributes('aria-label')).not.toContain('90%')
            expect(vi.getTimerCount()).toBe(0)
            dashboard.state.view!.quota = [quota('claude', 'work', 90)]
            await wrapper.vm.$nextTick()
            expect(vi.getTimerCount()).toBe(1)
            dashboard.state.view!.quota = []
            await wrapper.vm.$nextTick()
            expect(vi.getTimerCount()).toBe(0)
        } finally {
            wrapper.unmount()
            vi.useRealTimers()
        }
    })
    it('expires the repository current-account warning without warning for other repositories', async () => {
        vi.useFakeTimers()
        const dashboard = new Dashboard(() => ({start() {}, stop() {}, send() {}}))
        const current = {...quota('claude', 'current', 90), containers: ['alpha-box']}
        current.windows[0]!.resets_at = new Date(Date.now() + 2000).toISOString()
        const other = {...quota('codex', 'other', 95), containers: ['beta-box']}
        dashboard.state.view = {seq: 1, gathered_at: '', stale: false, stale_reason: null, columns: [], repos: [{prefix: 'alpha', containers: [{name: 'alpha-box'}]}], quota: [other, current]} as unknown as FrontPageView
        const router = createRouter({history: createMemoryHistory(), routes: [{path: '/repos/:prefix', name: 'repo', component: {template: '<div />'}}]})
        await router.push('/repos/alpha')
        const wrapper = mount(QuickSettings, {props: {context: 'containers'}, global: {plugins: [router], provide: {[DASHBOARD]: dashboard}}})
        try {
            expect(wrapper.get('button.quick-trigger').attributes('aria-label')).toContain('90%')
            await vi.advanceTimersByTimeAsync(2000)
            expect(wrapper.get('button.quick-trigger').attributes('aria-label')).not.toContain('90%')
            expect(vi.getTimerCount()).toBe(0)
        } finally { wrapper.unmount(); vi.useRealTimers() }
    })
    it('shows all accounts across repository navigation', async () => {
        const dashboard = new Dashboard(() => ({start() {}, stop() {}, send() {}}))
        dashboard.state.view = {seq: 1, gathered_at: '', stale: false, stale_reason: null, columns: [], repos: [{prefix: 'alpha', containers: [{name: 'alpha-box', agent: null, state: 'Running'}]}, {prefix: 'beta', containers: [{name: 'beta-box', agent: null, state: 'Running'}]}], quota: [{...quota('claude', 'other', 20), containers: ['beta-box']}, {...quota('codex', 'local', 30), containers: ['alpha-box']}]} as unknown as FrontPageView
        const router = createRouter({history: createMemoryHistory(), routes: [{path: '/', name: 'front', component: {template: '<div />'}}, {path: '/repos/:prefix', name: 'repo', component: {template: '<div />'}}]})
        await router.push('/repos/alpha')
        const wrapper = mount(QuickSettings, {attachTo: document.body, props: {context: 'containers'}, global: {plugins: [router], provide: {[DASHBOARD]: dashboard}}})
        try {
            await wrapper.get('button.quick-trigger').trigger('click')
            await flushPromises()
            const alphaRows = Array.from(document.querySelectorAll('[aria-label="Quota"] button'))
            expect(alphaRows.map(row => row.getAttribute('aria-label'))).toEqual(['Quota for codex local', 'Quota for claude other'])
            expect(alphaRows[0]!.getAttribute('aria-current')).toBe('true')
            await router.push('/repos/beta')
            await flushPromises()
            await wrapper.get('button.quick-trigger').trigger('click')
            await flushPromises()
            const rows = Array.from(document.querySelectorAll('[aria-label="Quota"] button'))
            expect(rows.map(row => row.getAttribute('aria-label'))).toEqual(['Quota for claude other', 'Quota for codex local'])
            expect(rows[0]!.getAttribute('aria-current')).toBe('true')
            expect(rows[1]!.hasAttribute('aria-current')).toBe(false)
        } finally { wrapper.unmount() }
    })
    it('uses quota membership rather than a child runner description', async () => {
        const dashboard = new Dashboard(() => ({start() {}, stop() {}, send() {}}))
        dashboard.state.view = {seq: 1, gathered_at: '', stale: false, stale_reason: null, columns: [], repos: [{prefix: 'repo', containers: [{name: 'box', agent: null, state: 'Running', child: {runner: 'claude-jb -P codex --model opus'}}]}], quota: [quota('codex', 'work', 90)]} as unknown as FrontPageView
        const router = createRouter({history: createMemoryHistory(), routes: [{path: '/', component: {template: '<div />'}}]})
        await router.push('/')
        const wrapper = mount(QuickSettings, {props: {context: 'container', container: 'box'}, global: {plugins: [router], provide: {[DASHBOARD]: dashboard}}})
        try {
            expect(wrapper.get('button.quick-trigger').attributes('aria-label')).toContain('90%')
        } finally { wrapper.unmount() }
    })
    it('shows all accounts in order without a current account when session container is unknown', async () => {
        const dashboard = new Dashboard(() => ({start() {}, stop() {}, send() {}}))
        dashboard.state.view = {seq: 1, gathered_at: '', stale: false, stale_reason: null, columns: [], repos: [], quota: [quota('claude', 'first', 95), quota('codex', 'second', 30)]} as FrontPageView
        const router = createRouter({history: createMemoryHistory(), routes: [{path: '/', component: {template: '<div />'}}]})
        await router.push('/')
        const wrapper = mount(QuickSettings, {attachTo: document.body, props: {context: 'session', session: {agent: 'claude', models: [], id: 's'}}, global: {plugins: [router], provide: {[DASHBOARD]: dashboard}}})
        try {
            await wrapper.get('button.quick-trigger').trigger('click')
            await flushPromises()
            const group = document.querySelector('[aria-label="Quota"]')!
            expect(Array.from(group.querySelectorAll('button')).map(button => button.getAttribute('aria-label'))).toEqual(['Quota for claude first', 'Quota for codex second'])
            expect(group.querySelector('[aria-current]')).toBeNull()
            expect(wrapper.get('button.quick-trigger').attributes('aria-label')).not.toContain('90%')
        } finally { wrapper.unmount() }
    })
    it('shows the session account and marks a 90 percent window', async () => {
        const dashboard = new Dashboard(() => ({start() {}, stop() {}, send() {}}))
        dashboard.state.view = {
            seq: 1, gathered_at: '', stale: false, stale_reason: null, columns: [],
            repos: [{prefix: 'repo', containers: [{name: 'box', card: {sessions: [{agent: 'claude', session_id: 's', quota_account: ['codex', 'work', null]}]}} as never]}],
            quota: [quota('claude', 'other', 95), quota('codex', 'default-profile', 99), {...quota('codex', 'work', 90), containers: []}],
        }
        const router = createRouter({history: createMemoryHistory(), routes: [{path: '/repos/:prefix', component: {template: '<div />'}}]})
        await router.push('/repos/repo')
        const wrapper = mount(QuickSettings, {attachTo: document.body, props: {context: 'session', container: 'box', session: {agent: 'claude', profile: 'codex', models: [], id: 's'}}, global: {plugins: [router], provide: {[DASHBOARD]: dashboard}}})
        expect(wrapper.get('button.quick-trigger').attributes('aria-label')).toContain('Quota at or above 90%')
        await wrapper.get('button.quick-trigger').trigger('click')
        await flushPromises()
        const quotaButtons = [...document.querySelectorAll('[aria-label="Quota"] button')]
        expect(quotaButtons.map(button => button.getAttribute('aria-label'))).toEqual([
            'Quota for codex work', 'Quota for claude other', 'Quota for codex default-profile',
        ])
        expect(quotaButtons.map(button => button.getAttribute('aria-current'))).toEqual(['true', null, null])
        const panel = document.querySelector('[role="dialog"][aria-label="Quick settings"]')!
        const ordered = [
            panel.querySelector('[aria-label="Display shortcuts"]')!,
            panel.querySelector('[aria-label="Quota"]')!,
            panel.querySelector('[aria-label="Notifications"]')!,
        ]
        const block = panel.querySelector('[aria-label="Quota"]')!
        expect(block.textContent).toContain('5h 90%')
        expect(block.textContent).not.toContain('Weekly')
        for (let index = 1; index < ordered.length; index++) {
            expect(ordered[index - 1]!.compareDocumentPosition(ordered[index]!) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy()
        }
        ;(document.querySelector('[aria-label="Quota for codex work"]') as HTMLButtonElement).click()
        await flushPromises()
        expect(document.body.textContent).toContain('Read-only logins')
        wrapper.unmount()
    })
})
