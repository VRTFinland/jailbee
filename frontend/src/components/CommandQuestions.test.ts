import {config, flushPromises, mount} from "@vue/test-utils"
config.global.stubs.DialogPortal = {template: "<slot />"}
import {afterEach, describe, expect, it, vi} from "vitest"
import {DASHBOARD, Dashboard} from "../dashboard"
import CommandQuestions from "./CommandQuestions.vue"
import QuickNotifications from "./QuickNotifications.vue"

const mounted: {unmount(): void}[] = []
afterEach(() => { for (const wrapper of mounted.splice(0)) wrapper.unmount() })

describe("Command questions overlay report", () => {
    it.each([[true, 'queue'], [false, 'none']] as const)("reports the notification list open=%s as overlay %s", (open, overlay) => {
        const dashboard = new Dashboard(() => ({start() {}, stop() {}, send() {}}))
        dashboard.state.actionsDisabled = false
        vi.spyOn(dashboard, 'notificationListOpen', 'get').mockReturnValue(open)
        const attention = vi.spyOn(dashboard, 'questionAttention')
        mounted.push(mount(CommandQuestions, {attachTo: document.body, global: {provide: {[DASHBOARD]: dashboard}}}))
        expect(attention).toHaveBeenCalled()
        expect(attention.mock.calls.at(-1)![0]).toMatchObject({overlay})
    })

    it("shows a notification row's log in the log dialog once the list closes", async () => {
        const dashboard = new Dashboard(() => ({start() {}, stop() {}, send() {}}))
        dashboard.state.actionsDisabled = false
        dashboard.state.actionEntries = [{entry_id: 2, argv: ['fork', 'review-2'], target: 'review-2', origin: 'Boox', state: 'failed', finished: true, output: 'boom\n'}]
        dashboard.state.notificationMenuOpen = true
        mounted.push(mount(CommandQuestions, {attachTo: document.body, global: {provide: {[DASHBOARD]: dashboard}}}))
        mounted.push(mount(QuickNotifications, {attachTo: document.body, global: {provide: {[DASHBOARD]: dashboard}}}))
        await flushPromises()
        expect(document.querySelector('[aria-label="Action output"]')).toBeNull()
        document.querySelector<HTMLElement>('.row-controls button[aria-label="Show log: fork review-2"]')!.click()
        await flushPromises()
        expect(dashboard.notificationListOpen).toBe(false)
        expect(document.querySelector('[aria-label="Action output"] [aria-label="Output for fork review-2"]')?.textContent?.trim()).toBe('boom')
    })
})
