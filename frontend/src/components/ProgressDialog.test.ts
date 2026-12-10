import {config, flushPromises, mount} from '@vue/test-utils'
import {afterEach, describe, expect, it, vi} from 'vitest'
import {DASHBOARD, Dashboard} from '../dashboard'
import ActionLogDialog from './ActionLogDialog.vue'
import {settings} from '../settings'

config.global.stubs.DialogPortal = {template: '<slot />'}

describe('command progress dialog', () => {
    afterEach(() => { document.body.innerHTML = '' })
    it('groups a bulk run and switches the output by container', async () => {
        const dashboard = new Dashboard(() => ({start() {}, stop() {}, send() {}}))
        dashboard.state.actionsDisabled = false
        dashboard.state.actionEntries = [
            {entry_id: 1, batch_id: 8, batch_members: ['one', 'two'], started_at: '2026-01-01T00:00:00Z', argv: ['merge', 'one', 'two'], display_command: 'jb merge <container>', target: 'one, two', origin: 'web', state: 'running', finished: false, output: 'first output'},
            {entry_id: 2, batch_id: 8, batch_members: ['three'], started_at: null, argv: ['merge', 'three'], display_command: 'jb merge <container>', target: 'three', origin: 'web', state: 'running', finished: false, output: 'second output'},
        ]
        dashboard.state.activeAction = 1
        dashboard.state.expandedActions[1] = true
        dashboard.state.expandedActions[2] = true
        const wrapper = mount(ActionLogDialog, {attachTo: document.body, global: {provide: {[DASHBOARD]: dashboard}}})
        await flushPromises()
        expect(wrapper.text()).toContain('Queued')
        expect(wrapper.text()).toContain('one')
        expect(wrapper.text()).toContain('two')
        expect(wrapper.text()).toContain('first output')
        await wrapper.findAll('button').find(button => button.text().includes('three'))!.trigger('click')
        expect(wrapper.text()).toContain('second output')
        expect(wrapper.text()).not.toContain('first output')
        wrapper.unmount()
    })
    it('switches between member output and the complete invocation output', async () => {
        const dashboard = new Dashboard(() => ({start() {}, stop() {}, send() {}}))
        dashboard.state.actionsDisabled = false
        dashboard.state.actionEntries = [{entry_id: 1, batch_id: 8, batch_members: ['one', 'two'], argv: ['merge'], target: 'one, two', origin: 'web', state: 'running', finished: false, output: 'shared plan', member_progress: {one: {state: 'done', output: 'one output'}, two: {state: 'running', output: 'two output'}}}]
        dashboard.state.activeAction = 1
        dashboard.state.expandedActions[1] = true
        const wrapper = mount(ActionLogDialog, {attachTo: document.body, global: {provide: {[DASHBOARD]: dashboard}}})
        await flushPromises()
        const button = (text: string) => wrapper.findAll('button').find(b => b.text().includes(text))!
        expect(button('one').text()).toContain('Done')
        expect(button('two').text()).toContain('Running')
        await button('one').trigger('click')
        expect(button('one').attributes('aria-pressed')).toBe('true')
        expect(button('two').attributes('aria-pressed')).toBe('false')
        expect(wrapper.text()).toContain('one output')
        expect(wrapper.text()).not.toContain('two output')
        await button('two').trigger('click')
        expect(button('one').attributes('aria-pressed')).toBe('false')
        expect(button('two').attributes('aria-pressed')).toBe('true')
        expect(wrapper.text()).toContain('two output')
        expect(wrapper.text()).not.toContain('one output')
        await button('All output').trigger('click')
        expect(wrapper.text()).toContain('shared plan')
        expect(wrapper.text()).not.toContain('two output')
        wrapper.unmount()
    })
    it('freezes each member independently in e-ink and marks unrun members', async () => {
        const previous = settings.displayProfile
        settings.displayProfile = 'eink'
        const dashboard = new Dashboard(() => ({start() {}, stop() {}, send() {}}))
        dashboard.state.actionsDisabled = false
        dashboard.state.actionEntries = [{entry_id: 1, batch_id: 8, batch_members: ['one', 'two'], argv: ['merge'], target: 'both', origin: 'web', state: 'running', finished: false, output: 'shared', member_progress: {one: {state: 'running', output: 'old one'}, two: {state: 'queued', output: ''}}}]
        dashboard.state.activeAction = 1
        dashboard.state.expandedActions[1] = true
        const wrapper = mount(ActionLogDialog, {attachTo: document.body, global: {provide: {[DASHBOARD]: dashboard}}})
        await flushPromises()
        const button = (text: string) => wrapper.findAll('button').find(b => b.text().includes(text))!
        await button('one').trigger('click')
        dashboard.state.actionEntries[0]!.member_progress!.one!.output = 'new one'
        dashboard.state.actionEntries[0]!.finished = true
        await flushPromises()
        expect(wrapper.text()).toContain('old one')
        expect(button('two').text()).toContain('Not run')
        await button('New output - update').trigger('click')
        expect(wrapper.text()).toContain('new one')
        await button('two').trigger('click')
        expect(wrapper.text()).not.toContain('new one')
        expect(wrapper.text()).not.toContain('shared')
        wrapper.unmount()
        settings.displayProfile = previous
    })
    it.each([
        ['pending', '', false, null],
        ['running', 'Working', false, null],
        ['done', 'Finished https://example.com/pr/7', true, null],
        ['failed', 'Failure output', true, 'Failed'],
    ] as const)('shows %s and its output', async (state, output, finished, error) => {
        const send = vi.fn()
        const dashboard = new Dashboard(() => ({start() {}, stop() {}, send}))
        dashboard.state.actionsDisabled = false
        dashboard.state.actionEntries = [{entry_id: 1, argv: ['pr', 'push', 'box'], display_command: 'jb pr push box', target: 'box', origin: 'web', state, finished, output, error}]
        dashboard.state.expandedActions[1] = true
        dashboard.state.activeAction = 1
        const wrapper = mount(ActionLogDialog, {attachTo: document.body, global: {provide: {[DASHBOARD]: dashboard}}})
        await flushPromises()
        expect(wrapper.text()).toContain('pr push box')
        expect(wrapper.text()).toContain('$ jb pr push box')
        if (output) expect(wrapper.text()).toContain(output)
        if (error) expect(wrapper.text()).toContain(error)
        if (state === 'done') expect(wrapper.get('a').attributes('href')).toBe('https://example.com/pr/7')
        const button = wrapper.findAll('button').find(b => b.text() === (finished ? 'Close' : 'Continue in background'))!
        expect(button).toBeTruthy()
        await button.trigger('click')
        expect(dashboard.state.activeAction).toBeNull()
        expect(send.mock.calls.some(([message]) => message.type === 'stop_action')).toBe(false)
        wrapper.unmount()
    })
})
