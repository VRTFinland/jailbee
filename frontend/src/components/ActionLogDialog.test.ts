import {config, flushPromises, mount} from "@vue/test-utils"
config.global.stubs.DialogPortal = {template: "<slot />"}
import {afterEach, describe, expect, it} from "vitest"
import {DASHBOARD, Dashboard} from "../dashboard"
import ActionLogDialog from "./ActionLogDialog.vue"
import type {ActionEntry} from "../protocol"

const mounted: {unmount(): void}[] = []
afterEach(() => { for (const wrapper of mounted.splice(0)) wrapper.unmount() })

const running: ActionEntry = {entry_id: 1, argv: ['destroy', 'feat-x'], target: 'feat-x', origin: 'Phone', state: 'running', finished: false, output: 'Stopping\n'}
const failed: ActionEntry = {entry_id: 2, argv: ['fork', 'review-2'], target: 'review-2', origin: 'Boox', state: 'failed', finished: true, error: 'disk quota', output: 'boom\n'}

function log(setup: (dashboard: Dashboard) => void = () => {}) {
    const dashboard = new Dashboard(() => ({start() {}, stop() {}, send() {}}))
    dashboard.start()
    dashboard.state.actionsDisabled = false
    dashboard.state.actionEntries = [failed, running]
    setup(dashboard)
    const wrapper = mount(ActionLogDialog, {attachTo: document.body, global: {provide: {[DASHBOARD]: dashboard}}})
    mounted.push(wrapper)
    const output = () => wrapper.find('[role="dialog"][aria-label="Action output"]')
    return {wrapper, dashboard, output}
}

describe("Action log dialog", () => {
    it("stays closed until an action is active", async () => {
        const {output} = log()
        await flushPromises()
        expect(output().exists()).toBe(false)
    })

    it("shows the active action's output with Dismiss, and Close ends it", async () => {
        const {dashboard, output} = log(d => { d.state.activeAction = 2 })
        await flushPromises()
        expect(output().get('[aria-label="Output for fork review-2"]').text()).toBe('boom')
        expect(output().find('[aria-label="Dismiss fork review-2"]').exists()).toBe(true)
        await output().findAll('button').find(b => b.text() === 'Close')!.trigger('click')
        await flushPromises()
        expect(dashboard.state.activeAction).toBeNull()
        expect(output().exists()).toBe(false)
    })

    it("offers Continue in background for a running action and follows its output", async () => {
        const {dashboard, output} = log(d => { d.state.activeAction = 1 })
        await flushPromises()
        expect(output().findAll('button').some(b => b.text() === 'Continue in background')).toBe(true)
        dashboard.state.actionEntries = [{...running, output: 'Stopping\nDone\n'}]
        await flushPromises()
        expect(output().get('[aria-label="Output for destroy feat-x"]').text()).toBe('Stopping\nDone')
    })

    it("dismisses from the output dialog the same instant", async () => {
        const {dashboard, output} = log(d => { d.state.activeAction = 2 })
        await flushPromises()
        await output().get('[aria-label="Dismiss fork review-2"]').trigger('click')
        await flushPromises()
        expect(dashboard.state.pendingDismiss).toContain('entry:2')
        expect(output().exists()).toBe(false)
        expect(dashboard.state.activeAction).toBeNull()
    })
})
