import {config, flushPromises, mount} from "@vue/test-utils"
config.global.stubs.DialogPortal = {template: "<slot />"}
import {afterEach, describe, expect, it, vi} from "vitest"
import {DASHBOARD, Dashboard} from "../dashboard"
import CommandQuestions from "./CommandQuestions.vue"
import QuickNotifications from "./QuickNotifications.vue"

const mounted: {unmount(): void}[] = []
afterEach(() => { for (const wrapper of mounted.splice(0)) wrapper.unmount() })

it("restores the size on demand and keeps the dialog size through follow-up questions", async () => {
    const dashboard = new Dashboard(() => ({start() {}, stop() {}, send() {}}))
    dashboard.state.actionsDisabled = false
    const question = {entry_id: 3, question_id: 1, prompt: {id: 1, kind: 'confirm' as const, question: 'Continue?', options: []}, can_answer: true, reason: null, show_now: true}
    dashboard.state.activeQuestion = question
    const wrapper = mount(CommandQuestions, {attachTo: document.body, global: {provide: {[DASHBOARD]: dashboard}}})
    mounted.push(wrapper)
    const dialog = () => wrapper.get('[role="dialog"][aria-label="Command question"]')
    const maximize = () => dialog().get('button[aria-label="Maximize dialog"]')
    expect(dialog().attributes('data-size')).toBe('normal')
    await maximize().trigger('click')
    expect(dialog().attributes('data-size')).toBe('maximized')
    await dialog().get('button[aria-label="Restore dialog size"]').trigger('click')
    expect(dialog().attributes('data-size')).toBe('normal')
    await maximize().trigger('click')
    dashboard.state.activeQuestion = {...question, question_id: 2, prompt: {...question.prompt, id: 2, question: 'Try again?'}}
    await flushPromises()
    expect(dialog().text()).toContain('Try again?')
    expect(dialog().attributes('data-size')).toBe('maximized')
})

it('keeps the same dialog from pending to asking', async () => {
    const dashboard = new Dashboard(() => ({start() {}, stop() {}, send() {}}))
    dashboard.state.actionsDisabled = false
    dashboard.state.pendingProgress = {requestId: 'merge', label: 'merge', target: 'box'}
    const wrapper = mount(CommandQuestions, {attachTo: document.body, global: {provide: {[DASHBOARD]: dashboard}}})
    mounted.push(wrapper)
    const dialog = () => wrapper.get('[role="dialog"][data-command-surface]')
    const original = dialog().element
    expect(dialog().text()).toContain('Waiting for command to start')
    expect(dialog().find('[data-cancel]').exists()).toBe(false)
    dashboard.state.pendingProgress = null
    dashboard.openQuestion({entry_id: 3, question_id: 1, prompt: {id: 1, kind: 'confirm', question: 'Continue?', options: []}, can_answer: true, reason: null, show_now: true})
    await flushPromises()
    expect(dialog().element).toBe(original)
    expect(dialog().text()).toContain('Continue?')
    expect(dialog().find('[data-cancel]').exists()).toBe(true)
})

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

    it('does not report the same open menu again when input mutates its contents', async () => {
        const dashboard = new Dashboard(() => ({start() {}, stop() {}, send() {}}))
        const attention = vi.spyOn(dashboard, 'questionAttention')
        mounted.push(mount(CommandQuestions, {attachTo: document.body, global: {provide: {[DASHBOARD]: dashboard}}}))
        const menu = document.createElement('div')
        menu.setAttribute('role', 'menu')
        document.body.append(menu)
        try {
            await flushPromises()
            expect(attention.mock.lastCall?.[0]).toMatchObject({overlay: 'other', interacted: false})
            attention.mockClear()
            menu.dispatchEvent(new Event('pointerdown', {bubbles: true}))
            menu.append(document.createElement('button'))
            await flushPromises()
            expect(attention.mock.calls.map(([state]) => [state.overlay, state.interacted])).toEqual([['other', true]])

            menu.remove()
            await flushPromises()
            expect(attention.mock.lastCall?.[0]).toMatchObject({overlay: 'none', interacted: false})
        } finally {
            menu.remove()
        }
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
        expect(document.querySelector('[role="dialog"] [aria-label="Output for $ jb fork review-2"]')?.textContent?.trim()).toBe('boom')
    })
})
