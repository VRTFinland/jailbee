import {config, flushPromises, mount} from "@vue/test-utils"
config.global.stubs.DialogPortal = {template: "<slot />"}
import {afterEach, describe, expect, it, vi} from "vitest"
import {DASHBOARD, Dashboard, QUESTION_KEY_GUARD_MS} from "../dashboard"
import {PROTOCOL_VERSION, type ClientMessage} from "../protocol"
import type {SocketHandlers} from "../socket"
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
            expect(attention.mock.lastCall?.[0]).toMatchObject({overlay: 'other'})
            attention.mockClear()
            menu.dispatchEvent(new Event('pointerdown', {bubbles: true}))
            menu.append(document.createElement('button'))
            await flushPromises()
            expect(attention.mock.calls.map(([state]) => state.overlay)).toEqual(['other'])

            menu.remove()
            await flushPromises()
            expect(attention.mock.lastCall?.[0]).toMatchObject({overlay: 'none'})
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

describe("Question key guard", () => {
    const question = {entry_id: 3, question_id: 1, prompt: {id: 1, kind: 'confirm' as const, question: 'Continue?', options: []}, can_answer: true, reason: null, show_now: true}

    function connected() {
        let handlers!: SocketHandlers
        const sent: ClientMessage[] = []
        const dashboard = new Dashboard(h => { handlers = h; return {start() {}, stop() {}, send(message: ClientMessage) { sent.push(message); return true }} })
        dashboard.start()
        handlers.onConnectionChange?.(true)
        handlers.onMessage({type: 'hello', v: PROTOCOL_VERSION, device_name: 'Phone'})
        dashboard.state.actionsDisabled = false
        mounted.push(mount(CommandQuestions, {attachTo: document.body, global: {provide: {[DASHBOARD]: dashboard}}}))
        const deliver = (show_now: boolean) => handlers.onMessage({type: 'action_questions', v: PROTOCOL_VERSION, questions: [{...question, show_now}]})
        const later = () => sent.filter(m => m.type === 'answer_question' && m.disposition === 'later')
        return {dashboard, sent, deliver, later}
    }
    /** A key as the browser delivers it to the focused element; true when nothing prevented it. */
    const press = (key: string) => (document.activeElement ?? document.body).dispatchEvent(new KeyboardEvent('keydown', {key, bubbles: true, cancelable: true}))
    const dialog = () => document.querySelector('[role="dialog"][aria-label="Command question"]')

    afterEach(() => { vi.useRealTimers() })

    it("ignores keys for the guard after a question opens by itself, then takes them", async () => {
        vi.useFakeTimers()
        const {deliver, later} = connected()
        deliver(true)
        await flushPromises()
        expect(dialog()).not.toBeNull()
        await vi.advanceTimersByTimeAsync(QUESTION_KEY_GUARD_MS - 1)
        expect(press('y')).toBe(false)
        expect(press('Enter')).toBe(false)
        expect(press('Escape')).toBe(false)
        await flushPromises()
        expect(later()).toEqual([])
        expect(dialog()).not.toBeNull()
        expect(dialog()!.querySelector('[data-keys-guarded]')).not.toBeNull()
        await vi.advanceTimersByTimeAsync(1)
        expect(dialog()!.querySelector('[data-keys-guarded]')).toBeNull()
        expect(press('y')).toBe(true)
        press('Escape')
        await flushPromises()
        expect(later()).toHaveLength(1)
        expect(dialog()).toBeNull()
    })

    it("cancels virtual-keyboard text input during the guard, then lets it through", async () => {
        vi.useFakeTimers()
        const {deliver} = connected()
        deliver(true)
        await flushPromises()
        const typeText = () => (document.activeElement ?? document.body).dispatchEvent(new InputEvent('beforeinput', {data: 'y', inputType: 'insertText', bubbles: true, cancelable: true}))
        await vi.advanceTimersByTimeAsync(QUESTION_KEY_GUARD_MS - 1)
        expect(typeText()).toBe(false)
        await vi.advanceTimersByTimeAsync(1)
        expect(typeText()).toBe(true)
    })

    it("takes keys at once in a question opened from the queue", async () => {
        vi.useFakeTimers()
        const {dashboard, deliver, later} = connected()
        deliver(false)
        await flushPromises()
        expect(dialog()).toBeNull()
        dashboard.openQuestion(dashboard.state.commandQuestions[0]!)
        await flushPromises()
        expect(dialog()).not.toBeNull()
        press('Escape')
        await flushPromises()
        expect(later()).toHaveLength(1)
    })

    it("does not guard clicks", async () => {
        vi.useFakeTimers()
        const {sent, deliver} = connected()
        deliver(true)
        await flushPromises()
        document.querySelector<HTMLElement>('[role="dialog"] [data-answer="yes"]')!.click()
        await flushPromises()
        expect(sent.filter(m => m.type === 'answer_question')).toEqual([expect.objectContaining({disposition: 'answer', value: true})])
    })

    it("reports table input as surface state only, never as an interaction", async () => {
        const {sent} = connected()
        await flushPromises()
        sent.length = 0
        document.body.dispatchEvent(new KeyboardEvent('keydown', {key: 'ArrowDown', bubbles: true}))
        document.body.dispatchEvent(new Event('pointerdown', {bubbles: true}))
        await flushPromises()
        const reports = sent.filter(m => m.type === 'question_attention')
        // Each input still refreshes the surface state, without an `interacted` flag
        // that would defer the question of an action this tab started.
        expect(reports).toHaveLength(2)
        for (const report of reports) expect(Object.keys(report).sort()).toEqual(['on_top', 'overlay', 'suspended', 'top_surface', 'type', 'v'])
    })
})
