import {flushPromises, mount} from "@vue/test-utils"
import {afterEach, describe, expect, it} from "vitest"
import {DASHBOARD, Dashboard} from "../dashboard"
import ActionAnnouncer from "./ActionAnnouncer.vue"
import type {ActionEntry} from "../protocol"
import {defineComponent, h, provide, shallowRef} from 'vue'
import AnswerPanel from './ui/AnswerPanel.vue'
import {ANNOUNCEMENT} from '../announcement'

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

it('announces answer confirmation through the app live region', async () => {
    const host = defineComponent({setup() {
        provide(ANNOUNCEMENT, shallowRef(null))
        return () => h('div', [h(ActionAnnouncer), h(AnswerPanel, {available: true, set: {questions: [{number: '1', title: 'Choose', body: 'Pick', options: [{letter: 'a', text: 'First'}], recommendation: 'a', start: 0, end: 1}]}})])
    }})
    const wrapper = mount(host)
    mounted.push(wrapper)
    await wrapper.get('[aria-label="Send (Enter)"]').trigger('click')
    await flushPromises()
    expect(wrapper.findAll('[aria-live="polite"]')).toHaveLength(1)
    expect(wrapper.get('.action-announcer').text()).toBe('Press Enter again to send')
})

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
