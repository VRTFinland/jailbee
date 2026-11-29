import {flushPromises, mount} from "@vue/test-utils"
import {afterEach, describe, expect, it} from "vitest"
import {DASHBOARD, Dashboard} from "../dashboard"
import ActionAnnouncer from "./ActionAnnouncer.vue"
import type {ActionEntry} from "../protocol"

const mounted: {unmount(): void}[] = []
afterEach(() => { for (const wrapper of mounted.splice(0)) wrapper.unmount() })

const running: ActionEntry = {entry_id: 1, argv: ['fork', 'review-2'], target: 'review-2', origin: 'Phone', state: 'running', finished: false}
const pulling: ActionEntry = {entry_id: 2, argv: ['git', 'pull', 'child-1'], target: 'child-1', origin: 'Phone', state: 'running', finished: false}

function announcer(entries: ActionEntry[] = []) {
    const dashboard = new Dashboard(() => ({start() {}, stop() {}, send() {}}))
    dashboard.state.actionEntries = entries
    const wrapper = mount(ActionAnnouncer, {global: {provide: {[DASHBOARD]: dashboard}}})
    mounted.push(wrapper)
    const region = () => wrapper.get('[aria-live="polite"]')
    return {dashboard, region}
}

describe("Action announcer", () => {
    it("is a polite status region that starts empty", () => {
        const {region} = announcer([running])
        expect(region().attributes('role')).toBe('status')
        expect(region().text()).toBe('')
    })

    it("announces a running action that finishes or fails", async () => {
        const {dashboard, region} = announcer([running, pulling])
        dashboard.state.actionEntries = [{...running, state: 'failed', finished: true, error: 'disk quota'}, pulling]
        await flushPromises()
        expect(region().text()).toBe('fork review-2 failed: disk quota')
        dashboard.state.actionEntries = [dashboard.state.actionEntries[0], {...pulling, state: 'done', finished: true}]
        await flushPromises()
        expect(region().text()).toBe('git pull child-1 finished')
    })

    it("stays quiet about actions that were already finished when they arrived", async () => {
        const {dashboard, region} = announcer([])
        dashboard.state.actionEntries = [{...running, state: 'failed', finished: true, error: 'old'}]
        await flushPromises()
        expect(region().text()).toBe('')
    })

    it("announces a refused request", async () => {
        const {dashboard, region} = announcer()
        dashboard.state.actionNotice = 'Container is busy'
        await flushPromises()
        expect(region().text()).toBe('Action refused: Container is busy')
    })
})
