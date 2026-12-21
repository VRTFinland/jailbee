import {afterEach, expect, it, vi} from "vitest"
import {mount} from "@vue/test-utils"
import AnswerPanel from "./AnswerPanel.vue"
import {ICON_PATHS} from "./material-symbols/paths"

function stubPhone(phone: boolean) {
    vi.stubGlobal("matchMedia", vi.fn(() => ({matches: phone, addEventListener: vi.fn(), removeEventListener: vi.fn()})))
}
afterEach(() => vi.unstubAllGlobals())
const q = (number: string, options: string[] = [], extra: object = {}) => ({number, title: `Title ${number}`, body: `Body ${number}`, options: options.map((text, i) => ({letter: "abcdef"[i]!, text})), recommendation: null, start: 0, end: 1, ...extra})

it('toggles the outgoing preview from the answer actions footer', async () => {
    const wrapper = mount(AnswerPanel, {props: {set: {questions: [q('1', ['First'], {recommendation: 'a'})]}, available: true, previewText: 'A draft'}})
    const button = wrapper.get('[role="group"][aria-label="Answer actions"] button[aria-label="Preview message"]')
    expect(button.attributes('aria-pressed')).toBe('false')
    expect(wrapper.find('[aria-label="Outgoing message preview"]').exists()).toBe(false)
    await button.trigger('click')
    expect(button.attributes('aria-pressed')).toBe('true')
    const region = wrapper.get('[role="region"][aria-label="Outgoing message preview"]')
    expect(region.text()).toContain('Outgoing message preview')
    expect(region.get('pre').text()).toBe('A draft')
    await button.trigger('click')
    expect(button.attributes('aria-pressed')).toBe('false')
    expect(wrapper.find('[aria-label="Outgoing message preview"]').exists()).toBe(false)
    wrapper.unmount()
})

it('scrolls the preview into view on open but not on close', async () => {
    const original = Object.getOwnPropertyDescriptor(Element.prototype, 'scrollIntoView')
    const scroll = vi.fn()
    Object.defineProperty(Element.prototype, 'scrollIntoView', {configurable: true, value: scroll})
    const wrapper = mount(AnswerPanel, {props: {set: {questions: [q('1', ['First'])]}, available: true}})
    try {
        const button = wrapper.get('button[aria-label="Preview message"]')
        await button.trigger('click')
        await wrapper.vm.$nextTick()
        const region = wrapper.get('[role="region"][aria-label="Outgoing message preview"]')
        expect(scroll).toHaveBeenCalledTimes(1)
        expect(scroll).toHaveBeenCalledWith({block: 'nearest'})
        expect(scroll.mock.instances[0]).toBe(region.element)
        await button.trigger('click')
        await wrapper.vm.$nextTick()
        expect(scroll).toHaveBeenCalledTimes(1)
    } finally {
        wrapper.unmount()
        if (original) Object.defineProperty(Element.prototype, 'scrollIntoView', original)
        else Reflect.deleteProperty(Element.prototype, 'scrollIntoView')
    }
})

it('arms on Enter and sends only on a second activation', async () => {
    const wrapper = mount(AnswerPanel, {props: {set: {questions: [q('1', ['First'], {recommendation: 'a'})]}, available: true}})
    await wrapper.get('input[value="a"]').trigger('keydown', {key: 'Enter'})
    expect(wrapper.emitted('send')).toBeUndefined()
    const confirm = wrapper.get('button[aria-label="Press Enter again to send"]')
    expect(confirm.attributes('title')).toBe('Press Enter again to send')
    await confirm.trigger('click')
    expect(wrapper.emitted('send')).toEqual([['Q1: a']])
    wrapper.unmount()
})

it('disarms when Escape is pressed on the focused Send button', async () => {
    const wrapper = mount(AnswerPanel, {attachTo: document.body, props: {set: {questions: [q('1', ['First'], {recommendation: 'a'})]}, available: true}})
    try {
        const send = wrapper.get('button[aria-label="Send (Enter)"]')
        ;(send.element as HTMLElement).focus()
        await send.trigger('click')
        await wrapper.get('button[aria-label="Press Enter again to send"]').trigger('keydown', {key: 'Escape'})
        expect(wrapper.find('button[aria-label="Send (Enter)"]').exists()).toBe(true)
        await wrapper.get('button[aria-label="Send (Enter)"]').trigger('click')
        expect(wrapper.emitted('send')).toBeUndefined()
    } finally { wrapper.unmount() }
})

it('retries a failed answer directly from the touch dialog', async () => {
    const wrapper = mount(AnswerPanel, {attachTo: document.body, props: {set: {questions: [q('1', ['First'], {recommendation: 'a'})]}, available: true, error: 'Delivery failed'}})
    try {
        const send = wrapper.get('button[aria-label="Send (Enter)"]')
        await send.trigger('pointerdown', {pointerType: 'touch'})
        await send.trigger('click')
        const retry = document.querySelector<HTMLButtonElement>('[data-send-retry]')
        expect(retry).not.toBeNull()
        retry!.click()
        await wrapper.vm.$nextTick()
        expect(wrapper.emitted('send')).toEqual([['Q1: a']])
    } finally { wrapper.unmount() }
})

it('reports a blocked answer attempt during availability checking', async () => {
    const wrapper = mount(AnswerPanel, {props: {set: {questions: [q('1', ['First'], {recommendation: 'a'})]}, available: false, displayedAvailable: true}})
    await wrapper.get('input[value="a"]').trigger('keydown', {key: 'Enter'})
    expect(wrapper.emitted('send')).toBeUndefined()
    expect(wrapper.emitted('blocked')).toEqual([[]])
    wrapper.unmount()
})

it.each([{busy: true, displayedAvailable: true}, {busy: false, displayedAvailable: false}])('does not allow partial sends while busy or unavailable: %o', async state => {
    const wrapper = mount(AnswerPanel, {props: {set: {questions: [q('1')]}, available: true, partialWarning: 'Partial answers', ...state}})
    const button = wrapper.get('button[aria-label^="Send"]')
    expect(button.attributes('disabled')).toBeDefined()
    await wrapper.get('textarea').trigger('keydown', {key: 'Enter'})
    expect(wrapper.emitted('send')).toBeUndefined()
    wrapper.unmount()
})

it('ignores repeated Enter while holding the key', async () => {
    const wrapper = mount(AnswerPanel, {props: {set: {questions: [q('1', ['First'], {recommendation: 'a'})]}, available: true}})
    const input = wrapper.get('input[value="a"]')
    await input.trigger('keydown', {key: 'Enter', repeat: true})
    expect(wrapper.find('[aria-label="Send (Enter)"]').exists()).toBe(true)
    await input.trigger('keydown', {key: 'Enter'})
    await input.trigger('keydown', {key: 'Enter', repeat: true})
    expect(wrapper.emitted('send')).toBeUndefined()
    await input.trigger('keydown', {key: 'Enter'})
    expect(wrapper.emitted('send')).toEqual([['Q1: a']])
    wrapper.unmount()
})

it('preserves repeated Shift+Enter newlines but prevents repeated send activation', async () => {
    const wrapper = mount(AnswerPanel, {props: {set: {questions: [q('1')]}, available: true}})
    try {
        const field = wrapper.get('textarea')
        await field.setValue('A multiline answer')
        const newline = new KeyboardEvent('keydown', {key: 'Enter', shiftKey: true, repeat: true, bubbles: true, cancelable: true})
        field.element.dispatchEvent(newline)
        expect(newline.defaultPrevented).toBe(false)
        for (const target of [field, wrapper.get('[aria-label="Send (Enter)"]')]) {
            const repeat = new KeyboardEvent('keydown', {key: 'Enter', repeat: true, bubbles: true, cancelable: true})
            target.element.dispatchEvent(repeat)
            expect(repeat.defaultPrevented).toBe(true)
        }
        expect(wrapper.emitted('send')).toBeUndefined()
    } finally { wrapper.unmount() }
})

it.each(['escape', 'edit', 'external', 'timer', 'hidden', 'busy', 'unavailable', 'preview', 'attachments', 'send-disabled'])('disarms on %s before allowing a send', async trigger => {
    vi.useFakeTimers()
    const wrapper = mount(AnswerPanel, {props: {set: {questions: [q('1', ['First', 'Second'], {recommendation: 'a'})]}, available: true}})
    try {
        await wrapper.get('[aria-label="Send (Enter)"]').trigger('click')
        if (trigger === 'escape') await wrapper.get('input[value="a"]').trigger('keydown', {key: 'Escape'})
        if (trigger === 'edit') await wrapper.get('input[value="b"]').setValue()
        if (trigger === 'external') await wrapper.setProps({answers: [{value: 'b', note: ''}]})
        if (trigger === 'preview') await wrapper.setProps({previewText: 'A draft from another device'})
        if (trigger === 'attachments') await wrapper.setProps({attachments: [new File(['x'], 'notes.txt')]})
        if (trigger === 'send-disabled') { await wrapper.setProps({sendDisabled: true}); await wrapper.setProps({sendDisabled: false}) }
        if (trigger === 'timer') { vi.advanceTimersByTime(5000); await wrapper.vm.$nextTick() }
        if (trigger === 'hidden') { await wrapper.setProps({visible: false}); await wrapper.setProps({visible: true}) }
        if (trigger === 'busy') { await wrapper.setProps({busy: true}); await wrapper.setProps({busy: false}) }
        if (trigger === 'unavailable') { await wrapper.setProps({available: false}); await wrapper.setProps({available: true}) }
        expect(wrapper.find('[aria-label="Press Enter again to send"]').exists()).toBe(false)
        await wrapper.get('[aria-label="Send (Enter)"]').trigger('click')
        expect(wrapper.emitted('send')).toBeUndefined()
        expect(wrapper.find('[aria-label="Press Enter again to send"]').exists()).toBe(true)
    } finally { wrapper.unmount(); vi.useRealTimers() }
})

it('chooseAt selects a valid option and refuses hidden, busy or invalid choices', async () => {
    const set = {questions: [q('1', ['First']), q('2', ['Second', 'Third'])]}
    const wrapper = mount(AnswerPanel, {props: {set, available: true, visible: true}})
    wrapper.vm.chooseAt(1, 'b')
    await wrapper.vm.$nextTick()
    expect(wrapper.vm.currentStep()).toBe(1)
    expect(wrapper.emitted('choose')).toEqual([[1, 'b']])
    expect((wrapper.get('input[value="b"]').element as HTMLInputElement).checked).toBe(true)
    await wrapper.setProps({visible: false})
    wrapper.vm.chooseAt(0, 'a')
    await wrapper.setProps({visible: true, busy: true})
    wrapper.vm.chooseAt(0, 'a')
    await wrapper.setProps({busy: false})
    wrapper.vm.chooseAt(0, 'z')
    wrapper.vm.chooseAt(99, 'a')
    expect(wrapper.vm.currentStep()).toBe(1)
    expect(wrapper.emitted('choose')).toEqual([[1, 'b']])
})

it("shows a titled compact answer with a selected recommendation", () => {
    const wrapper = mount(AnswerPanel, {props: {set: {questions: [q("1", ["First", "Second"], {recommendation: "a"})]}, available: true}})
    expect(wrapper.get('.question-title').text()).toBe('Q1 - Title 1')
    expect(wrapper.get('.question-title strong').text()).toBe('Title 1')
    expect(wrapper.find('legend').exists()).toBe(false)
    expect((wrapper.get('input[value="a"]').element as HTMLInputElement).checked).toBe(true)
    expect(wrapper.get('input[value="a"] + span').classes()).toContain('recommended')
    expect(wrapper.findAll('fieldset label span').map(chip => chip.text())).toEqual(['a', 'b', 'Other'])
})

it('names the free answer without a visible label', () => {
    const wrapper = mount(AnswerPanel, {props: {set: {questions: [q('1')]}, available: true}})
    const input = wrapper.get('textarea[placeholder="Type your answer…"]')
    const label = wrapper.get(`label[for="${input.attributes('id')}"]`)
    expect(label.attributes('hidden')).toBeDefined()
    expect(label.text()).toBe('Answer')
    expect(input.attributes('aria-labelledby')).toBe(label.attributes('id'))
})

it("shows short option pills and emits selection for the conversation", async () => {
    const wrapper = mount(AnswerPanel, {props: {set: {questions: [q("1", ["Long description", "Another description"], {recommendation: "a"})]}, available: true}})
    expect(wrapper.text()).not.toContain("Long description")
    expect(wrapper.get('[value="a"]').element.closest("label")?.querySelector(".recommended")?.textContent).toBe("a")
    await wrapper.get('[value="b"]').setValue()
    expect(wrapper.emitted("choose")?.[0]).toEqual([0, "b"])
})

it('keeps the selection while busy and disables every answer chip', async () => {
    const wrapper = mount(AnswerPanel, {props: {set: {questions: [q('1', ['First', 'Second'], {recommendation: 'a'})]}, available: true}})
    await wrapper.get('input[value="b"]').setValue()
    expect((wrapper.get('input[value="a"]').element as HTMLInputElement).checked).toBe(false)
    await wrapper.setProps({busy: true})
    expect(wrapper.findAll('input[type="radio"]').every(input => (input.element as HTMLInputElement).disabled)).toBe(true)
    expect((wrapper.get('input[value="b"]').element as HTMLInputElement).checked).toBe(true)
    await wrapper.get('input[value="a"]').trigger('keydown', {key: 'a'})
    expect(wrapper.emitted('choose')).toEqual([[0, 'b']])
})

it("clears the conversation selection when choosing Other", async () => {
    const wrapper = mount(AnswerPanel, {props: {set: {questions: [q("1", ["First"], {recommendation: "a"})]}, available: true}})
    await wrapper.get('input[value="other"]').setValue(true)
    expect(wrapper.emitted("choose")).toEqual([[0, ""]])
})

it.each([false, true])("never repeats the question body and has no show-question control (phone: %s)", phone => {
    stubPhone(phone)
    const wrapper = mount(AnswerPanel, {props: {set: {questions: [q("1", ["x"]), q("2")]}, available: true}})
    expect(wrapper.text()).not.toContain("Body 1")
    expect(wrapper.find(".show-question").exists()).toBe(false)
    expect(wrapper.find(".question-body").exists()).toBe(false)
    expect(wrapper.text()).not.toMatch(/show question/i)
})

it("keeps the question title as the control that shows the question in the conversation", async () => {
    stubPhone(true)
    const wrapper = mount(AnswerPanel, {props: {set: {questions: [q("1", ["x"])]}, available: true}})
    await wrapper.get(".question-title").trigger("click")
    expect(wrapper.emitted("show")).toEqual([[0]])
})

it("ends every lettered question with Other, which opens a field and sends its text", async () => {
    stubPhone(false)
    const sent: string[] = []
    const wrapper = mount(AnswerPanel, {props: {set: {questions: [q("2.1", ["First", "Second"])]}, available: true, onSend: (text: string) => sent.push(text)}})
    const labels = wrapper.findAll("fieldset label").map(label => label.text())
    expect(labels.at(-1)).toBe("Other")
    expect(wrapper.find('textarea.ui-input-auto-grow').exists()).toBe(false)
    await wrapper.get('input[value="other"]').setValue(true)
    await wrapper.get('textarea.ui-input-auto-grow').setValue("my own")
    await wrapper.get('button[aria-label^="Send"]').trigger("click")
    await wrapper.get('[aria-label="Press Enter again to send"]').trigger('click')
    expect(sent).toEqual(["Q2.1: my own"])
})

it("keeps the note beside a chosen letter and leaves Other empty-blocking", async () => {
    stubPhone(false)
    const wrapper = mount(AnswerPanel, {props: {set: {questions: [q("1", ["First"])]}, available: true}})
    await wrapper.get('input[value="a"]').setValue(true)
    await wrapper.get('button[aria-label="Optional note"]').trigger("click")
    expect(wrapper.text()).toContain("Optional note")
    await wrapper.get('input[value="other"]').setValue(true)
    expect(wrapper.get('button[aria-label^="Send"]').attributes("disabled")).toBeDefined()
})

it("lays short pills side by side regardless of option text", () => {
    stubPhone(false)
    const short = "x".repeat(24)
    const inline = mount(AnswerPanel, {props: {set: {questions: [q("1", [short, "y"])]}, available: true}})
    expect(inline.get("fieldset").classes()).toContain("inline")
    const stacked = mount(AnswerPanel, {props: {set: {questions: [q("1", [short + "x", "y"])]}, available: true}})
    expect(stacked.get("fieldset").classes()).toContain("inline")
})

it("shows progress and dots by answered state; a dot opens its question; phones get the count only", async () => {
    stubPhone(false)
    const set = {questions: [q("1", ["a1"], {recommendation: "a"}), q("2", ["a2"]), q("3", ["a3"])]}
    const wrapper = mount(AnswerPanel, {props: {set, available: true}})
    expect(wrapper.get(".progress").text()).toBe("· 1/3")
    const dots = wrapper.findAll(".dot")
    expect(dots.map(dot => dot.classes().includes("answered"))).toEqual([true, false, false])
    expect(dots[0]!.classes()).toContain("current")
    await dots[2]!.trigger("click")
    expect(wrapper.get(".progress").text()).toBe("· 3/3")
    expect(wrapper.findAll(".dot")[2]!.classes()).toContain("current")
    await wrapper.get('input[value="a"]').setValue(true)
    expect(wrapper.findAll(".dot")[2]!.classes()).toContain("answered")
    stubPhone(true)
    const phone = mount(AnswerPanel, {props: {set, available: true}})
    expect(phone.get(".progress").text()).toBe("· 1/3")
    expect(phone.find(".dot").exists()).toBe(false)
})

it("renders Markdown while preserving plain option names", async () => {
    const question = {number: '1', title: 'Pick `one`', titleHtml: 'Pick <code>one</code>', body: '**Bold**', bodyHtml: '<p><strong>Bold</strong></p><ul><li>Item</li></ul><pre><code>Example</code></pre>', options: [{letter: 'a', text: 'Use `code`', html: 'Use <code>code</code>'}], recommendation: null, start: 0, end: 1}
    stubPhone(true)
    const wrapper = mount(AnswerPanel, {props: {set: {questions: [question]}, available: true}})
    expect(wrapper.find('header code').exists()).toBe(false)
    expect(wrapper.find('label code').exists()).toBe(false)
    expect(wrapper.get('input[type=radio]').attributes('aria-label')).toBe('a) Use `code`')
})

it("groups note and discard opposite previous and next", () => {
    const questions = ['1', '2'].map(number => ({number, title: 'Choice', body: 'Choose', options: [], recommendation: null, start: 0, end: 1}))
    const wrapper = mount(AnswerPanel, {props: {set: {questions}, available: true}})
    const footer = wrapper.get('footer')
    const groups = footer.findAll('[role="group"]')
    expect(groups).toHaveLength(2)
    expect(groups[0]!.findAll('button').map(button => button.attributes('aria-label'))).toEqual(['Preview message', 'Optional note', 'Discard answers'])
    expect(groups[1]!.findAll('button').map(button => button.attributes('aria-label'))).toEqual(['Previous (Shift+Enter)', 'Next (Enter)'])
    expect(wrapper.get('[aria-label="Discard answers"]').attributes('data-variant')).toBe('danger')
})

it("keeps the question title and actions in one compact header with a discard footer", () => {
    const set = {questions: [{number: '1', title: "Deploy", body: "Choose the safest route", options: [], recommendation: null, start: 0, end: 1}]}
    const wrapper = mount(AnswerPanel, {props: {set, available: true}})
    const header = wrapper.get('header')
    expect(header.text()).toContain('Q1')
    expect(header.text()).not.toContain('Choose the safest route')
    expect(header.find('[aria-label="Answer steps"]').exists()).toBe(false)
    expect(wrapper.find('footer [aria-label="Show in conversation"]').exists()).toBe(false)
    expect(header.get('button[aria-label="Show Q1 in conversation"]').attributes('title')).toBe('Q1 - Deploy')
    expect(wrapper.get('.panel-content').element.contains(wrapper.get('textarea').element)).toBe(true)
    expect(wrapper.get('.panel-content').element.contains(wrapper.get('footer').element)).toBe(false)
    expect(wrapper.get('button[aria-label="Discard answers"] path').attributes('d')).toBe(ICON_PATHS.delete)
    expect(wrapper.get('button[aria-label="Discard answers"]').attributes('data-variant')).toBe('danger')
    const send = wrapper.get('button[aria-label^="Send (Enter)"]')
    expect(send.classes()).toContain('icon-button')
    expect(send.text()).toBe('')
})

it("identifies the source of an older question in its accessible name and tooltip", () => {
    const question = {number: '2', title: "Old", body: "Earlier question", options: [], recommendation: null, start: 0, end: 1, older: true, sourceLabel: "earlier message 1"}
    const wrapper = mount(AnswerPanel, {props: {set: {questions: [question]}, available: true}})
    const title = wrapper.get('button[aria-label^="Show Q2 in conversation"]')
    expect(title.attributes('aria-label')).toContain('earlier message 1')
    expect(title.attributes('title')).toContain('earlier message 1')
})

it("marks merged steps with their source and sends the entire sequence", async () => {
    const questions = [
        {number: '2', title: "Old", body: "Earlier question", options: [], recommendation: null, start: 0, end: 1, sourceId: "old-message", sourceIndex: 0, older: true},
        {number: '12', title: "New", body: "Latest question", options: [], recommendation: null, start: 0, end: 1, sourceId: "new-message", sourceIndex: 0, older: false},
    ]
    const wrapper = mount(AnswerPanel, {props: {set: {questions}, answers: [{value: "Operations", note: ""}, {value: "Platform", note: ""}], available: true}})
    expect(wrapper.get('button[aria-label="Show Q2 in conversation"]').text()).toBe("Q2 - Old")
    await wrapper.get('[aria-label="Next (Enter)"]').trigger("click")
    await wrapper.get('[aria-label="Send (Enter)"]').trigger("click")
    await wrapper.get('[aria-label="Press Enter again to send"]').trigger('click')
    expect(wrapper.emitted("send")?.[0]).toEqual(["Q2: Operations\nQ12: Platform"])
})

it("keeps the open state, current source question and note focus when earlier steps merge", async () => {
    const current = {number: '12', title: "Current", body: "Choose", options: [], recommendation: null, start: 0, end: 1, sourceId: "old"}
    const wrapper = mount(AnswerPanel, {attachTo: document.body, props: {
        set: {questions: [{...current, number: '3'}, current]}, available: true,
        answers: [{value: "first", note: ""}, {value: "second", note: "keep"}],
    }})
    try {
        await wrapper.get('[aria-label="Next (Enter)"]').trigger("click")
        const note = wrapper.get('textarea.ui-input-auto-grow').element as HTMLTextAreaElement
        note.focus()
        await wrapper.setProps({set: {questions: [{...current, number: '1', sourceId: "new"}, {...current, number: '3'}, current]},
            answers: [{value: "", note: ""}, {value: "first", note: ""}, {value: "second", note: "keep"}]})
        expect(wrapper.find('[aria-label="Show Q12 in conversation"]').exists()).toBe(true)
        expect(document.activeElement).toBe(note)
        expect(note.value).toBe("keep")
    } finally { wrapper.unmount() }
})

it("opens a completely new source on its first question instead of the previous summary", async () => {
    const question = {number: '1', title: "Old", body: "Who?", options: [], recommendation: null, start: 0, end: 1, sourceId: "old"}
    const wrapper = mount(AnswerPanel, {props: {set: {questions: [question]}, available: true}})
    await wrapper.setProps({set: {questions: [{...question, sourceId: "new", title: "New"}]}})
    expect(wrapper.find('[aria-label="Show Q1 in conversation"]').exists()).toBe(true)
    expect(wrapper.get('header').text()).toContain("Q1")
    expect(wrapper.find('textarea').exists()).toBe(true)
})

it("places questions only on user open or step actions, not initial display or source arrival", async () => {
    const question = {number: '1', title: "Choice", body: "Choose", options: [], recommendation: null, start: 0, end: 1, sourceId: "old"}
    const wrapper = mount(AnswerPanel, {props: {set: {questions: [question]}, available: true}})
    await wrapper.vm.$nextTick()
    expect(wrapper.emitted('show')).toBeUndefined()
    await wrapper.setProps({set: {questions: [{...question, sourceId: 'new'}, {...question, number: '2', sourceId: 'new'}]}})
    expect(wrapper.emitted('show')).toBeUndefined()
    await wrapper.setProps({visible: false})
    await wrapper.setProps({visible: true})
    expect(wrapper.emitted('show')).toBeUndefined()
    await wrapper.vm.openAnswers()
    expect(wrapper.emitted('show')).toEqual([[0]])
    await wrapper.get('[aria-label="Next (Enter)"]').trigger('click')
    await wrapper.get('[aria-label="Previous (Shift+Enter)"]').trigger('click')
    await wrapper.get('[aria-label="Next (Enter)"]').trigger('click')
    expect(wrapper.emitted('show')).toEqual([[0], [1], [0], [1]])
})

it("advances free-text Enter through questions to the summary without sending", async () => {
    const set = {questions: ['1', '2'].map(number => ({number, title: "Choice", body: "Choose", options: [], recommendation: number === '2' ? "yes" : null, start: 0, end: 1}))}
    const wrapper = mount(AnswerPanel, {props: {set, available: true}})
    for (const options of [{shiftKey: true}, {isComposing: true}, {keyCode: 229}]) {
        const event = new KeyboardEvent("keydown", {key: "Enter", bubbles: true, cancelable: true, ...options})
        wrapper.get('textarea').element.dispatchEvent(event)
        expect(event.defaultPrevented).toBe(false)
    }
    await wrapper.get('textarea').trigger("keydown", {key: "Enter"})
    expect(wrapper.get('header').text()).toContain("Q2")
    expect(wrapper.emitted("send")).toBeUndefined()
    await wrapper.get('input[value="yes"]').trigger("keydown", {key: "Enter"})
    expect(wrapper.emitted("send")).toBeUndefined()
    await wrapper.get('[aria-label="Previous (Shift+Enter)"]').trigger('click')
    await wrapper.get('textarea').setValue("hello")
    await wrapper.get('textarea').trigger('keydown', {key: 'Enter'})
    await wrapper.get('input[value="yes"]').trigger('keydown', {key: 'Enter'})
    await wrapper.get('input[value="yes"]').trigger('keydown', {key: 'Enter'})
    expect(wrapper.emitted("send")?.[0]).toEqual(["Q1: hello\nQ2: yes"])
})

it("keeps an answer when collapsed and offers send only in the summary", async () => {
    const wrapper = mount(AnswerPanel, {props: {set: {questions: [{number: '1', title: "Choice", body: "Choose", options: [{letter: "a", text: "First"}, {letter: "b", text: "Second"}], recommendation: "a", start: 0, end: 1}]}, available: true}})
    expect(wrapper.text()).toContain("Q1")
    expect(wrapper.find('button[aria-label="Send answers"]').exists()).toBe(false)
    await wrapper.get('input[value="b"]').setValue()
    expect((wrapper.get('input[value="b"]').element as HTMLInputElement).checked).toBe(true)
    await wrapper.get('button[aria-label="Send (Enter)"]').trigger("click")
    await wrapper.get('[aria-label="Press Enter again to send"]').trigger('click')
    expect(wrapper.emitted("send")?.[0]).toEqual(["Q1: b"])
})

it("requires confirmation before discarding the answer set and lets the user keep it", async () => {
    const set = {questions: [{number: '1', title: "Choice", body: "Choose", options: [], recommendation: null, start: 0, end: 1}]}
    const wrapper = mount(AnswerPanel, {props: {set, available: true}})
    await wrapper.get('textarea').setValue('keep this')
    await wrapper.get('[aria-label="Discard answers"]').trigger('click')
    expect(wrapper.emitted('discard')).toBeUndefined()
    await wrapper.get('[aria-label="Keep answers"]').trigger('click')
    expect((wrapper.get('textarea').element as HTMLTextAreaElement).value).toBe('keep this')
    expect(wrapper.find('[aria-label="Confirm discard answers"]').exists()).toBe(false)
    await wrapper.get('[aria-label="Discard answers"]').trigger('click')
    await wrapper.get('[aria-label="Confirm discard answers"]').trigger('click')
    expect(wrapper.emitted('discard')).toEqual([[]])
})

it("keeps the discard confirmation when the same questions arrive with rendered Markdown", async () => {
    const question = {number: '1', title: "Choice", body: "Choose", options: [], recommendation: null, start: 0, end: 1, sourceId: "m1"}
    const wrapper = mount(AnswerPanel, {props: {set: {questions: [question]}, available: true}})
    await wrapper.get('[aria-label="Discard answers"]').trigger('click')
    await wrapper.setProps({set: {questions: [{...question, titleHtml: "<em>Choice</em>", bodyHtml: "<p>Choose</p>"}]}})
    expect(wrapper.find('[aria-label="Keep answers"]').exists()).toBe(true)
    expect(wrapper.find('[aria-label="Confirm discard answers"]').exists()).toBe(true)
})

it("keeps an opened empty note when the same questions arrive with rendered Markdown", async () => {
    const question = {number: '1', title: "Choice", body: "Choose", options: [], recommendation: null, start: 0, end: 1, sourceId: "m1"}
    const wrapper = mount(AnswerPanel, {props: {set: {questions: [question]}, available: true}})
    await wrapper.get('[aria-label="Optional note"]').trigger('click')
    expect(wrapper.find('textarea.ui-input-auto-grow').exists()).toBe(true)
    await wrapper.setProps({set: {questions: [{...question, titleHtml: "<em>Choice</em>", bodyHtml: "<p>Choose</p>"}]}})
    expect(wrapper.find('textarea.ui-input-auto-grow').exists()).toBe(true)
})

it("opens Other as a focused answer and builds its text without a duplicate note", async () => {
    const set = {questions: [{number: '2', title: "Confirm", body: "Proceed?", options: [], recommendation: "yes", start: 0, end: 1}]}
    const wrapper = mount(AnswerPanel, {attachTo: document.body, props: {set, available: true}})
    try {
        expect(wrapper.find('textarea').exists()).toBe(false)
        expect(wrapper.find('textarea.ui-input-auto-grow').exists()).toBe(false)
        await wrapper.get('input[value="other"]').setValue()
        const note = wrapper.get('textarea.ui-input-auto-grow')
        expect(document.activeElement).toBe(note.element)
        await note.setValue('Not yet')
        await wrapper.get('[aria-label="Send (Enter)"]').trigger('click')
        await wrapper.get('[aria-label="Press Enter again to send"]').trigger('click')
        expect(wrapper.emitted("send")?.[0]).toEqual(['Q2: Not yet'])
    } finally { wrapper.unmount() }
})

it("toggles notes, retains them across steps and exposes footer tooltips", async () => {
    const questions = ['1', '2'].map(number => ({number, title: 'Choice', body: 'Choose', options: [{letter: 'a', text: 'Alpha'}], recommendation: 'a', start: 0, end: 1}))
    const wrapper = mount(AnswerPanel, {props: {set: {questions}, available: true}})
    const footer = wrapper.get('footer')
    for (const button of footer.findAll('button')) expect(button.attributes('title')).toBe(button.attributes('aria-label'))
    expect(wrapper.find('textarea.ui-input-auto-grow').exists()).toBe(false)
    expect(wrapper.get('[aria-label="Optional note"] svg').html()).not.toBe(wrapper.get('[aria-label="Write message"] svg').html())
    await wrapper.get('button[aria-label="Optional note"]').trigger('click')
    await wrapper.get('textarea.ui-input-auto-grow').setValue('remember')
    expect(wrapper.get('button[aria-label="Optional note"]').attributes('data-variant')).toBe('tonal')
    await wrapper.get('[aria-label="Next (Enter)"]').trigger('click')
    expect(wrapper.find('textarea.ui-input-auto-grow').exists()).toBe(false)
    await wrapper.get('[aria-label="Previous (Shift+Enter)"]').trigger('click')
    expect((wrapper.get('textarea.ui-input-auto-grow').element as HTMLTextAreaElement).value).toBe('remember')
})

it("last Next returns to the first unanswered question and places it", async () => {
    const questions = ['1', '2', '3'].map(number => ({number, title: 'Who', body: 'Choose', options: [], recommendation: null, start: 0, end: 1}))
    const wrapper = mount(AnswerPanel, {props: {set: {questions}, available: true,
        answers: [{value: '', note: ''}, {value: 'filled', note: ''}, {value: 'last', note: ''}]}})
    await wrapper.get('[aria-label="Next (Enter)"]').trigger('click')
    await wrapper.get('[aria-label="Next (Enter)"]').trigger('click')
    await wrapper.get('[aria-label="Send (Enter)"]').trigger('click')
    expect(wrapper.find('[aria-label="Show Q1 in conversation"]').exists()).toBe(true)
    expect(wrapper.emitted('show')?.at(-1)).toEqual([0])
    expect(wrapper.emitted('send')).toBeUndefined()
})

it('names unavailable Send without duplicating its reason', () => {
    const wrapper = mount(AnswerPanel, {props: {set: {questions: [q('1', ['First'], {recommendation: 'a'})]}, available: false, error: 'Session not running'}})
    const group = wrapper.get('.send-control')
    expect(group.attributes('aria-label')).toBe('Unavailable: Send (Enter)')
    expect(wrapper.get(`#${group.attributes('aria-describedby')}`).text()).toBe('Session not running')
    wrapper.unmount()
})

it("disables last Next with a reason while chat is unavailable", async () => {
    const question = {number: '1', title: 'Who', body: 'Choose', options: [], recommendation: 'yes', start: 0, end: 1}
    const wrapper = mount(AnswerPanel, {props: {set: {questions: [question]}, available: false}})
    const next = wrapper.get('footer [aria-label^="Send (Enter)"]')
    expect(next.attributes('disabled')).toBeDefined()
    expect(next.attributes('aria-label')).toContain('Messaging is unavailable')
    expect(next.attributes('title')).toBe(next.attributes('aria-label'))
})

it("keeps Other selected when its text is yes and explains why empty text cannot advance", async () => {
    const set = {questions: [{number: '2', title: "Confirm", body: "Proceed?", options: [], recommendation: "yes", start: 0, end: 1}]}
    const wrapper = mount(AnswerPanel, {props: {set, available: true}})
    await wrapper.get('input[value="other"]').setValue()
    const next = wrapper.get('footer [aria-label^="Send (Enter)"]')
    expect(next.attributes('disabled')).toBeDefined()
    expect(next.attributes('aria-label')).toContain('Answer this question first')
    await next.trigger('click')
    expect(wrapper.emitted("send")).toBeUndefined()
    await wrapper.get('textarea.ui-input-auto-grow').setValue('yes')
    expect((wrapper.get('input[value="other"]').element as HTMLInputElement).checked).toBe(true)
    await wrapper.get('[aria-label="Send (Enter)"]').trigger('click')
    await wrapper.get('[aria-label="Press Enter again to send"]').trigger('click')
    expect(wrapper.emitted("send")?.[0]).toEqual(['Q2: yes'])
})

it("offers yes and open answers and reports external draft changes", async () => {
    const set = {questions: [{number: '2', title: "Open", body: "Explain", options: [], recommendation: "yes", start: 0, end: 1}]}
    const wrapper = mount(AnswerPanel, {props: {set, available: false, answers: [{value: "yes", note: ""}]}})
    expect((wrapper.get('input[value="yes"]').element as HTMLInputElement).checked).toBe(true)
    await wrapper.get('input[value="other"]').setValue()
    await wrapper.setProps({answers: [{value: "", note: ""}]})
    await wrapper.get('textarea.ui-input-auto-grow').setValue("A custom answer")
    expect(wrapper.emitted("update:answers")?.at(-1)).toEqual([[{value: "A custom answer", note: ""}]])
    await wrapper.get('[aria-label="Show Q2 in conversation"]').trigger("click")
    expect(wrapper.emitted("show")?.[0]).toEqual([0])
})

it("re-checks Yes on the next lettered question after a letter was chosen on the previous one", async () => {
    stubPhone(false)
    const set = {questions: [q("1", ["First", "Second"], {recommendation: "yes"}), q("2", ["First", "Second"], {recommendation: "yes"})]}
    const wrapper = mount(AnswerPanel, {props: {set, available: true}})
    await wrapper.get('input[value="b"]').setValue(true)
    await wrapper.get('button[aria-label^="Next"]').trigger("click")
    const checked = wrapper.findAll('input[type="radio"]').filter(input => (input.element as HTMLInputElement).checked).map(input => (input.element as HTMLInputElement).value)
    expect(checked).toEqual(["yes"])
})

it("hints that a lone letter typed into Other counts as that option", async () => {
    stubPhone(false)
    const wrapper = mount(AnswerPanel, {props: {set: {questions: [q("1", ["First", "Second"])]}, available: true}})
    await wrapper.get('input[value="other"]').setValue(true)
    expect(wrapper.get('textarea.ui-input-auto-grow').attributes("placeholder")).toContain("lone letter")
})

it("opens the question another device has open, without scrolling the conversation", async () => {
    const questions = ["1", "2", "3"].map(number => ({number, title: `Step ${number}`, body: "Choose", options: [], recommendation: null, start: 0, end: 1, sourceId: "m"}))
    const wrapper = mount(AnswerPanel, {props: {set: {questions}, available: true, openQuestion: "m:3"}})
    expect(wrapper.get('header').text()).toContain("Q3")
    await wrapper.setProps({openQuestion: "m:2"})
    expect(wrapper.get('header').text()).toContain("Q2")
    // Not a question of this panel: stays where it is.
    await wrapper.setProps({openQuestion: "other:1"})
    expect(wrapper.get('header').text()).toContain("Q2")
    expect(wrapper.emitted('show')).toBeUndefined()
    expect(wrapper.emitted('update:openQuestion')).toBeUndefined()
})

it('keeps the first pending question on re-entry despite a late shared step', async () => {
    const questions = ['2', '3', '4'].map(number => ({...q(number, ['First'], {recommendation: 'a'}), sourceId: 'm'}))
    const wrapper = mount(AnswerPanel, {props: {set: {questions}, available: true, openQuestion: 'm:3'}})
    try {
        expect(wrapper.get('.question-title').text()).toContain('Q3')
        wrapper.vm.selectFirst()
        await wrapper.setProps({openQuestion: 'm:2'})
        expect(wrapper.get('.question-title').text()).toContain('Q2')
        // A shared draft can arrive after this tab has already selected Q2.
        await wrapper.setProps({openQuestion: 'm:4'})
        expect(wrapper.get('.question-title').text()).toContain('Q2')
        expect(wrapper.emitted('show')).toBeUndefined()

        await wrapper.get('[aria-label="Next (Enter)"]').trigger('click')
        expect(wrapper.get('.question-title').text()).toContain('Q3')
        await wrapper.setProps({openQuestion: 'm:2'})
        expect(wrapper.get('.question-title').text()).toContain('Q2')
    } finally { wrapper.unmount() }
})

it("reports a step the user opens as the open question, not one only displayed", async () => {
    const questions = ["1", "2"].map(number => ({number, title: "Choice", body: "Choose", options: [], recommendation: null, start: 0, end: 1, sourceId: "m"}))
    const wrapper = mount(AnswerPanel, {props: {set: {questions}, available: true}})
    await wrapper.vm.openAnswers()
    expect(wrapper.emitted('update:openQuestion')).toBeUndefined()
    await wrapper.get('[aria-label="Next (Enter)"]').trigger('click')
    await wrapper.get('[aria-label="Previous (Shift+Enter)"]').trigger('click')
    expect(wrapper.emitted('update:openQuestion')).toEqual([["m:2"], ["m:1"]])
})

it("follows a shared open sub-question such as Q2.1", async () => {
    const questions = ["2", "2.1", "3"].map(number => ({number, title: `Step ${number}`, body: "Choose", options: [], recommendation: null, start: 0, end: 1, sourceId: "m"}))
    const wrapper = mount(AnswerPanel, {props: {set: {questions}, available: true, openQuestion: "m:2.1"}})
    expect(wrapper.get('header').text()).toContain("Q2.1")
    await wrapper.get('[aria-label="Next (Enter)"]').trigger('click')
    expect(wrapper.emitted('update:openQuestion')).toEqual([["m:3"]])
})

it("goes to the shared open question when its set arrives after it", async () => {
    const question = {number: "1", title: "First", body: "Choose", options: [], recommendation: null, start: 0, end: 1, sourceId: "m"}
    const wrapper = mount(AnswerPanel, {props: {set: {questions: [question]}, available: true, openQuestion: "late:7"}})
    await wrapper.setProps({set: {questions: [question, {...question, number: "7", title: "Late", sourceId: "late"}]}})
    expect(wrapper.get('header').text()).toContain("Q7")
})

it("keeps each panel's radio group to itself when two panels share a document", async () => {
    const set = {questions: [q("1", ["First", "Second"], {recommendation: "a"})]}
    const one = mount(AnswerPanel, {attachTo: document.body, props: {set, available: true}})
    const two = mount(AnswerPanel, {attachTo: document.body, props: {set, available: true}})
    await two.get('input[value="b"]').setValue()
    expect((one.get('input[value="a"]').element as HTMLInputElement).checked).toBe(true)
    expect((two.get('input[value="b"]').element as HTMLInputElement).checked).toBe(true)
    one.unmount()
    two.unmount()
})

it("renders the optional note as a one-row growing multi-line field", async () => {
    stubPhone(false)
    const wrapper = mount(AnswerPanel, {props: {set: {questions: [q("1", ["First"])]}, answers: [{value: "a", note: ""}], available: true}})
    await wrapper.get('button[aria-label="Optional note"]').trigger("click")
    const note = wrapper.get('textarea.ui-input-auto-grow')
    expect(note.attributes("rows")).toBe("1")
    expect(wrapper.find('input[type="text"]').exists()).toBe(false)
    await note.setValue("line one\nline two")
    expect(wrapper.emitted("update:answers")?.at(-1)?.[0]).toEqual([{value: "a", note: "line one\nline two"}])
})

it("keeps Enter as next step and Shift+Enter as a new line in the note", async () => {
    stubPhone(false)
    const wrapper = mount(AnswerPanel, {props: {set: {questions: [q("1", ["First"]), q("2", ["Second"])]}, answers: [{value: "a", note: "x"}, {value: "", note: ""}], available: true}})
    const note = wrapper.get('textarea.ui-input-auto-grow')
    const shift = new KeyboardEvent("keydown", {key: "Enter", shiftKey: true, bubbles: true, cancelable: true})
    note.element.dispatchEvent(shift)
    expect(shift.defaultPrevented).toBe(false)
    const plain = new KeyboardEvent("keydown", {key: "Enter", bubbles: true, cancelable: true})
    note.element.dispatchEvent(plain)
    expect(plain.defaultPrevented).toBe(true)
})
