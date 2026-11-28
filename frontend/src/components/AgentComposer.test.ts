import {mount} from "@vue/test-utils"
import {beforeEach, describe, expect, it, vi} from "vitest"
import {ICON_PATHS} from "./ui/material-symbols/paths"

beforeEach(() => localStorage.setItem("jailbee.composerExpanded", "1"))
import AgentComposer from "./AgentComposer.vue"

it("exposes a failed send on the retry button without a status line", async () => {
    const w = mount(AgentComposer, {props: {available: true, initialExpanded: true, draft: 'Retry me', error: 'Network failed'}})
    const button = w.get('[aria-label="Send message"]')
    expect(button.attributes('aria-describedby')).toBeTruthy()
    expect(w.find('[role="status"]').exists()).toBe(false)
    await button.trigger('focusin')
    expect(w.get('[role="tooltip"]').text()).toBe('Network failed')
    await button.trigger('click')
    expect(w.emitted('send')?.[0]).toEqual(['Retry me'])
    await w.get('textarea').setValue('Edited')
    expect(button.attributes('aria-describedby')).toBeUndefined()
})

it("opens the failure explanation on touch long press without sending", async () => {
    vi.useFakeTimers()
    const w = mount(AgentComposer, {props: {available: true, draft: 'Retry', error: 'Failed'}})
    const button = w.get('[aria-label="Send message"]')
    await button.trigger('pointerdown', {pointerType: 'touch'})
    await vi.advanceTimersByTimeAsync(500)
    expect(w.get('[role="tooltip"]').classes()).toContain('is-open')
    await button.trigger('pointerup', {pointerType: 'touch'})
    await button.trigger('click')
    expect(w.emitted('send')).toBeUndefined()
    await button.trigger('click')
    expect(w.emitted('send')?.[0]).toEqual(['Retry'])
    w.unmount()
    vi.useRealTimers()
})

it("offers multiple file selection", () => {
    const w = mount(AgentComposer, {props: {available: true, initialExpanded: true, uploadsEnabled: true}})
    expect(w.get('input[type=file]').attributes('multiple')).toBeDefined()
})

it("adds dropped files in order and ignores drops when disabled", async () => {
    const files = [new File(['a'], 'first.txt'), new File(['b'], 'second.txt')]
    const w = mount(AgentComposer, {props: {available: true, initialExpanded: true, uploadsEnabled: true}})
    await w.trigger('drop', {dataTransfer: {files}})
    expect(w.emitted('update:attachments')?.[0]).toEqual([files])
    await w.setProps({uploadsEnabled: false})
    await w.trigger('drop', {dataTransfer: {files}})
    expect(w.emitted('update:attachments')).toHaveLength(1)
    expect(w.find('[aria-label="Attach file"]').exists()).toBe(false)
})

it("counts multipart framing in the total limit", async () => {
    const file = new File(['a'], 'a.txt')
    const w = mount(AgentComposer, {props: {available: true, initialExpanded: true, uploadsEnabled: true, attachments: [file], maxRequestBytes: 10}})
    await vi.waitFor(() => expect(w.get('[role=alert]').text()).toContain('request size'))
    expect(w.get('[aria-label="Send message"]').attributes('disabled')).toBeDefined()
})

it("previews safe images and revokes object URLs on removal", async () => {
    const create = vi.fn(() => 'blob:preview')
    const revoke = vi.fn()
    vi.stubGlobal('URL', Object.assign(URL, {createObjectURL: create, revokeObjectURL: revoke}))
    const image = new File(['x'], 'photo.png', {type: 'image/png'})
    const svg = new File(['x'], 'unsafe.svg', {type: 'image/svg+xml'})
    const w = mount(AgentComposer, {props: {available: true, initialExpanded: true, uploadsEnabled: true, attachments: [image, svg]}})
    expect(w.findAll('img')).toHaveLength(1)
    expect(create).toHaveBeenCalledTimes(1)
    await w.setProps({attachments: []})
    expect(revoke).toHaveBeenCalledWith('blob:preview')
    w.unmount()
    vi.unstubAllGlobals()
})

it("reuses multipart framing when the draft changes", async () => {
    const blob = vi.spyOn(Request.prototype, 'blob')
    const file = new File(['x'], 'a.txt')
    const w = mount(AgentComposer, {props: {available: true, initialExpanded: true, uploadsEnabled: true, attachments: [file], maxRequestBytes: 10000}})
    await vi.waitFor(() => expect(blob).toHaveBeenCalledTimes(1))
    await w.get('textarea').setValue('first')
    await w.get('textarea').setValue('second\nline')
    expect(blob).toHaveBeenCalledTimes(1)
    w.unmount()
    blob.mockRestore()
})

it("counts CRLF normalization in multipart text", async () => {
    const file = new File(['x'], 'a.txt')
    const form = new FormData()
    form.append('text', '')
    form.append('files', file)
    const base = (await new Request('http://localhost/', {method: 'POST', body: form}).blob()).size
    const w = mount(AgentComposer, {props: {available: true, initialExpanded: true, uploadsEnabled: true, attachments: [file], draft: 'a\nb', maxRequestBytes: base + 3}})
    await vi.waitFor(() => expect(w.get('[role=alert]').text()).toContain('request size'))
})

it("includes UTF-8 text bytes in the request limit", async () => {
    const file = new File(['x'], 'a.txt')
    const w = mount(AgentComposer, {props: {available: true, initialExpanded: true, uploadsEnabled: true, attachments: [file], draft: 'éé', maxRequestBytes: 4}})
    expect(w.get('[role=alert]').text()).toContain('request size')
})

it("pastes images without intercepting ordinary text", async () => {
    const w = mount(AgentComposer, {props: {available: true, initialExpanded: true, uploadsEnabled: true}})
    const image = new File(['a'], 'image.png', {type: 'image/png'})
    const event = new Event('paste', {bubbles: true, cancelable: true})
    Object.defineProperty(event, 'clipboardData', {value: {items: [{kind: 'file', type: 'image/png', getAsFile: () => image}, {kind: 'string', type: 'text/plain'}]}})
    w.get('textarea').element.dispatchEvent(event)
    expect(event.defaultPrevented).toBe(false)
    expect(w.emitted('update:attachments')?.[0]).toEqual([[image]])
    await w.setProps({uploadsEnabled: false})
    w.get('textarea').element.dispatchEvent(event)
    expect(w.emitted('update:attachments')).toHaveLength(1)
})

it("ignores pasted and dropped files while answering questions", async () => {
    const set = {questions: [{number: 1, title: 'Choose', body: 'Pick', options: [], recommendation: null, start: 0, end: 1}]}
    const w = mount(AgentComposer, {props: {available: true, uploadsEnabled: true, set}})
    const image = new File(['a'], 'image.png', {type: 'image/png'})
    const event = new Event('paste', {bubbles: true, cancelable: true})
    Object.defineProperty(event, 'clipboardData', {value: {items: [{kind: 'file', type: 'image/png', getAsFile: () => image}]}})
    w.get('textarea').element.dispatchEvent(event)
    await w.trigger('drop', {dataTransfer: {files: [image]}})
    expect(w.emitted('update:attachments')).toBeUndefined()
})

it("shows ordered chips and marks the file exceeding the count", async () => {
    const files = [new File(['a'], 'first.txt'), new File(['b'], 'second.txt')]
    const w = mount(AgentComposer, {props: {available: true, initialExpanded: true, uploadsEnabled: true, attachments: files, maxFiles: 1}})
    expect(w.text().indexOf('first.txt')).toBeLessThan(w.text().indexOf('second.txt'))
    expect(w.get('[role=alert]').text()).toContain('Too many')
    expect(w.get('[aria-label="Send message"]').attributes('disabled')).toBeDefined()
    await w.get('[aria-label="Remove second.txt"]').trigger('click')
    expect(w.emitted('update:attachments')?.[0]).toEqual([[files[0]]])
})

it("blocks an oversized attachment before send", async () => {
    const file = new File(["abc"], "notes.txt")
    const w = mount(AgentComposer, {props: {available: true, initialExpanded: true, uploadsEnabled: true, attachments: [file], maxFileBytes: 2}})
    expect(w.get('[role="alert"]').classes()).toContain('ui-field-error')
    expect(w.text()).toContain("File exceeds")
    expect(w.get('[aria-label="Send message"]').attributes('disabled')).toBeDefined()
})

it("allows an attachment-only message and removal", async () => {
    const file = new File(["abc"], "notes.txt")
    const w = mount(AgentComposer, {props: {available: true, initialExpanded: true, uploadsEnabled: true, attachments: [file]}})
    expect(w.text()).toContain("notes.txt")
    await w.get('[aria-label="Send message"]').trigger('click')
    expect(w.emitted('send')?.[0]).toEqual([""])
    await w.get('[aria-label="Remove notes.txt"]').trigger('click')
    expect(w.emitted('update:attachments')?.[0]).toEqual([[]])
})

describe("agent composer", () => {
    it.each(['message', 'answer'])("uses the collapse symbol to hide %s mode without losing the draft", async mode => {
        const set = mode === 'answer' ? {questions: [{number: 1, title: 'Choose', body: 'Pick', options: [], recommendation: null, start: 0, end: 1}]} : undefined
        const w = mount(AgentComposer, {props: {available: true, initialExpanded: true, draft: 'Keep this draft', set}})
        expect(w.get('[aria-label="Hide composer"] svg path').attributes('d')).toBe(ICON_PATHS["collapse-content"])
        await w.get('[aria-label="Hide composer"]').trigger('click')
        await w.get('[aria-label^="Message agent"]').trigger('click')
        if (mode === 'answer') await w.get('[aria-label="Write message"]').trigger('click')
        expect((w.get('.composer-controls textarea').element as HTMLTextAreaElement).value).toBe('Keep this draft')
        w.unmount()
    })
    it("shows the current question on opening and navigating answers", async () => {
        const question = {title: 'Choose', body: 'Pick', options: [], recommendation: null, start: 0, end: 1}
        const w = mount(AgentComposer, {props: {available: true, set: {questions: [{...question, number: 1}, {...question, number: 2}]}}})
        await w.vm.$nextTick()
        expect(w.emitted('show')).toBeUndefined()
        await w.vm.openAnswers()
        expect(w.emitted('show')?.at(-1)).toEqual([0])
        await w.get('[aria-label="Next (Enter)"]').trigger('click')
        expect(w.emitted('show')?.at(-1)).toEqual([1])
        await w.get('[aria-label="Previous (Shift+Enter)"]').trigger('click')
        expect(w.emitted('show')?.at(-1)).toEqual([0])
        await w.get('[aria-label="Write message"]').trigger('click')
        await w.get('[aria-label="Back to questions (2)"]').trigger('click')
        expect(w.emitted('show')?.at(-1)).toEqual([0])
    })
    it("switches between answers and message while preserving a draft", async () => {
        const set = {questions: [{number: 1, title: "Deploy", body: "Choose", options: [], recommendation: null, start: 0, end: 1}]}
        const w = mount(AgentComposer, {attachTo: document.body, props: {available: true, set}})
        expect(w.find('[aria-label="Answer questions"]').exists()).toBe(true)
        expect(w.find('.composer-controls textarea').exists()).toBe(false)
        await w.get('[aria-label="Write message"]').trigger('click')
        expect(w.get('[aria-label="Answer questions"]').isVisible()).toBe(false)
        await w.get('.composer-controls textarea').setValue('draft')
        await w.get('button[aria-label="Back to questions (1)"]').trigger('click')
        expect(w.find('[aria-label="Answer questions"]').exists()).toBe(true)
        await w.get('[aria-label="Write message"]').trigger('click')
        expect((w.get('.composer-controls textarea').element as HTMLTextAreaElement).value).toBe('draft')
    })
    it("keeps the pending badge when the composer is hidden", async () => {
        const set = {questions: [{number: 1, title: "Deploy", body: "Choose", options: [], recommendation: null, start: 0, end: 1}]}
        const w = mount(AgentComposer, {attachTo: document.body, props: {available: true, set}})
        await w.get('[aria-label="Hide composer"]').trigger('click')
        expect(w.get('[aria-label="Answer questions"]').isVisible()).toBe(false)
        expect(w.find('[aria-label="Message agent, 1 pending question"]').exists()).toBe(true)
        expect(w.get('.badge').text()).toBe('1')
        w.unmount()
    })
    it("sends answers directly without replacing a message draft", async () => {
        const set = {questions: [{number: 1, title: 'Choose', body: 'Pick', options: [{letter: 'a', text: 'Alpha'}], recommendation: 'a', start: 0, end: 1}]}
        const w = mount(AgentComposer, {props: {available: true, initialExpanded: true, set, draft: 'Unsent draft'}})
        await w.get('button[aria-label="Send (Enter)"]').trigger('click')
        expect(w.emitted('build-answers')).toHaveLength(1)
        expect(w.emitted('send-answers')?.[0]).toEqual(['Q1: a'])
        expect(w.emitted('update:draft')).toBeUndefined()
    })
    it("collapses on mobile, persists a choice and preserves the draft", async () => {
        localStorage.removeItem("jailbee.composerExpanded")
        const oldWidth = window.innerWidth
        Object.defineProperty(window, "innerWidth", {configurable: true, value: 390})
        const w = mount(AgentComposer, {attachTo: document.body, props: {available: true, draft: "draft"}})
        expect(w.find("textarea").exists()).toBe(false)
        await w.get('[aria-label="Message agent"]').trigger("click")
        expect(document.activeElement).toBe(w.get("textarea").element)
        await w.get('[aria-label="Hide composer"]').trigger("click")
        expect(w.find("textarea").exists()).toBe(false)
        await w.get('[aria-label="Message agent"]').trigger("click")
        expect((w.get("textarea").element as HTMLTextAreaElement).value).toBe("draft")
        expect(localStorage.getItem("jailbee.composerExpanded")).toBe("1")
        w.unmount()
        Object.defineProperty(window, "innerWidth", {configurable: true, value: oldWidth})
        localStorage.removeItem("jailbee.composerExpanded")
    })
    it("collapses to one labelled icon without a status row and expands with focus", async () => {
        const w = mount(AgentComposer, {attachTo: document.body, props: {available: false, reason: "No live agent", initialExpanded: false}})
        expect(w.findAll('button')).toHaveLength(1)
        const button = w.get('[aria-label="Message agent"]')
        expect(button.attributes('title')).toBe('Message agent')
        expect(button.text()).toBe('')
        expect(button.find('svg').exists()).toBe(true)
        expect(w.find('[role="status"]').exists()).toBe(false)
        expect(w.find('textarea').exists()).toBe(false)
        await w.setProps({available: true})
        await button.trigger('click')
        expect(document.activeElement).toBe(w.get('textarea').element)
        expect(w.find('[role="status"]').exists()).toBe(false)
        await w.get('[aria-label="Hide composer"]').trigger('click')
        w.unmount()
    })
    it("sends on Enter but not Shift+Enter or IME composition", async () => {
        const w = mount(AgentComposer, {props: {available: true, draft: "hello"}})
        const field = w.get("textarea")
        for (const options of [{shiftKey: true}, {isComposing: true}, {keyCode: 229}]) {
            const event = new KeyboardEvent("keydown", {key: "Enter", bubbles: true, cancelable: true, ...options})
            field.element.dispatchEvent(event)
            expect(event.defaultPrevented).toBe(false)
        }
        expect(w.emitted("send")).toBeUndefined()
        await field.trigger("keydown", {key: "Enter"})
        expect(w.emitted("send")?.[0]).toEqual(["hello"])
    })
    it("starts with one row and keeps keyboard sending without a newline button", () => {
        const w = mount(AgentComposer, {props: {available: true}})
        const field = w.get('textarea').element as HTMLTextAreaElement
        expect(field.rows).toBe(1)
        expect(field.getAttribute('enterkeyhint')).toBe('send')
        expect(w.find('[aria-label="Insert newline"]').exists()).toBe(false)
        w.unmount()
    })
    it("keeps success states out of the composer across collapse and reopen", async () => {
        const w = mount(AgentComposer, {props: {available: true, status: 'Waiting for transcript'}})
        expect(w.find('[role="status"]').exists()).toBe(false)
        await w.get('[aria-label="Hide composer"]').trigger('click')
        await w.setProps({status: 'Delivered'})
        await w.get('[aria-label="Message agent"]').trigger('click')
        expect(w.find('[role="status"]').exists()).toBe(false)
        await w.setProps({status: 'Pasted; transcript confirmation unavailable'})
        expect(w.find('[role="status"]').exists()).toBe(false)
        w.unmount()
    })
    it("emits the intact message and exposes sending state", async () => {
        const w = mount(AgentComposer, {props: {available: true}})
        await w.get("textarea").setValue("first\nsecond")
        await w.get('[aria-label="Send message"]').trigger("click")
        expect(w.emitted("send")?.[0]).toEqual(["first\nsecond"])
        await w.setProps({sending: true})
        expect(w.get('[aria-label="Send message"]').attributes("disabled")).toBeDefined()
        expect(w.get('[aria-label="Send message"]').attributes("aria-busy")).toBe("true")
    })
    it("locks the draft while waiting and exposes it to the parent", async () => {
        const w = mount(AgentComposer, {props: {available: true, draft: "first draft"}})
        await w.get("textarea").setValue("changed draft")
        await w.setProps({awaiting: true, status: "Waiting for transcript"})
        expect(w.get("textarea").attributes("readonly")).toBeDefined()
        expect(w.get("textarea").attributes("disabled")).toBeUndefined()
        expect(w.get('[aria-label="Send message"]').attributes("disabled")).toBeDefined()
        await w.get('[aria-label="Send message"]').trigger("click")
        expect(w.emitted("send")).toBeUndefined()
        expect(w.emitted("update:draft")?.[0]).toEqual(["changed draft"])
        await w.setProps({awaiting: false, draft: "", status: "Delivered"})
        expect((w.get("textarea").element as HTMLTextAreaElement).value).toBe("")
    })
    it("retains text on refusal and explains unavailable chat", async () => {
        const w = mount(AgentComposer, {props: {available: true}})
        await w.get("textarea").setValue("keep me")
        await w.setProps({error: "No pane"})
        expect((w.get("textarea").element as HTMLTextAreaElement).value).toBe("keep me")
        expect(w.text()).toContain("No pane")
        await w.setProps({available: false, reason: "Not permitted"})
        expect(w.get("textarea").attributes("disabled")).toBeDefined()
        expect(w.get('[role="tooltip"]').text()).toBe("No pane")
    })
})

it("reports the visible current question when the active source changes", async () => {
    const first = {number: 1, title: 'First', body: 'Pick', options: [], recommendation: null, start: 0, end: 1, sourceId: 'one', older: false}
    const w = mount(AgentComposer, {props: {available: true, initialExpanded: true, set: {questions: [first, {...first, number: 2}]}}})
    await w.vm.$nextTick()
    await w.vm.$nextTick()
    expect(w.emitted('answer-visible')?.at(-1)).toEqual([0])
    await w.get('[aria-label="Next (Enter)"]').trigger('click')
    await w.setProps({set: {questions: [{...first, older: true}, {...first, number: 2, sourceId: 'two'}]}})
    await w.vm.$nextTick()
    expect(w.emitted('answer-visible')?.at(-1)).toEqual([0])
    w.unmount()
})
