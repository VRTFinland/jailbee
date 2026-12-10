import {config, flushPromises, mount} from '@vue/test-utils'
import {afterEach, describe, expect, it, vi} from 'vitest'
import {DASHBOARD, Dashboard} from '../dashboard'
import ActionLogDialog from './ActionLogDialog.vue'

config.global.stubs.DialogPortal = {template: '<slot />'}

describe('command progress dialog', () => {
    afterEach(() => { document.body.innerHTML = '' })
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
