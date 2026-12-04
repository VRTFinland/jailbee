import {mount} from '@vue/test-utils'
import userEvent from '@testing-library/user-event'
import {expect, it, vi} from 'vitest'
import AgentComposer from './AgentComposer.vue'

it('leaves the message field on Escape without hiding the card', async () => {
    const user = userEvent.setup()
    const w = mount(AgentComposer, {attachTo: document.body, props: {available: true, initialExpanded: true, draft: 'keep me'}})
    await user.click(w.get('textarea').element)
    await user.keyboard('{Escape}')
    expect(document.activeElement).toBe(w.get('[aria-label="Hide composer"]').element)
    expect((w.get('textarea').element as HTMLTextAreaElement).value).toBe('keep me')
    w.unmount()
})

it('focuses the visible hide control on Escape with answers retained', async () => {
    const user = userEvent.setup()
    const set = {questions: [{number: '1', title: 'Choose', body: 'Pick', options: [{letter: 'a', text: 'Alpha'}], recommendation: 'a', start: 0, end: 1}]}
    const w = mount(AgentComposer, {attachTo: document.body, props: {available: true, initialExpanded: true, set}})
    await user.click(w.get('[aria-label="Write message"]').element)
    await user.keyboard('{Escape}')
    expect(document.activeElement).toBe(w.get('.composer-controls [aria-label="Hide composer"]').element)
    w.unmount()
})

it('focuses the recommended option when answers open', async () => {
    const user = userEvent.setup()
    const set = {questions: [{number: '1', title: 'Choose', body: 'Pick one', options: [{letter: 'a', text: 'Alpha'}, {letter: 'b', text: 'Beta'}], recommendation: 'b', start: 0, end: 1}]}
    const w = mount(AgentComposer, {attachTo: document.body, props: {available: true, initialExpanded: true, set}})
    await w.vm.openAnswers()
    expect(document.activeElement).toBe(w.get('input[value="b"]').element)
    await user.keyboard('a')
    expect((w.get('input[value="a"]').element as HTMLInputElement).checked).toBe(true)
    await user.keyboard('{ArrowDown}')
    expect((w.get('input[value="b"]').element as HTMLInputElement).checked).toBe(true)
    await user.keyboard('{ArrowUp}')
    expect((w.get('input[value="a"]').element as HTMLInputElement).checked).toBe(true)
    await user.keyboard('{ArrowRight}')
    expect((w.get('input[value="b"]').element as HTMLInputElement).checked).toBe(true)
    await user.keyboard('{ArrowLeft}')
    expect((w.get('input[value="a"]').element as HTMLInputElement).checked).toBe(true)
    await user.keyboard('{Enter}')
    expect(w.emitted('send-answers')).toBeUndefined()
    await user.keyboard('{Enter}')
    expect(w.emitted('send-answers')).toBeTruthy()
    w.unmount()
})

it('accepts yes and escapes from a note to the option then folds', async () => {
    const user = userEvent.setup()
    const set = {questions: [{number: '1', title: 'Confirm', body: 'Proceed', options: [], recommendation: 'yes', start: 0, end: 1}]}
    const w = mount(AgentComposer, {attachTo: document.body, props: {available: true, initialExpanded: true, set}})
    await w.vm.openAnswers()
    await user.keyboard('y')
    expect((w.get('input[value="yes"]').element as HTMLInputElement).checked).toBe(true)
    await user.click(w.get('button[aria-label="Optional note"]').element)
    await user.keyboard('{Escape}')
    expect(document.activeElement).toBe(w.get('input[value="yes"]').element)
    await user.keyboard('{Escape}')
    expect(w.get('[aria-label="Answer questions"]').isVisible()).toBe(false)
    expect(document.activeElement).toBe(w.get('[aria-label^="Message agent,"]').element)
    w.unmount()
})

it('reserves e-ink page letters while accepting other options', async () => {
    const user = userEvent.setup()
    const host = document.createElement('div')
    host.dataset.profile = 'eink'
    document.body.append(host)
    const set = {questions: [{number: '1', title: 'Choose', body: 'Pick', options: [{letter: 'a', text: 'Alpha'}, {letter: 'n', text: 'North'}, {letter: 'm', text: 'More'}], recommendation: 'a', start: 0, end: 1}]}
    const w = mount(AgentComposer, {attachTo: host, props: {available: true, initialExpanded: true, set}})
    await w.vm.openAnswers()
    await user.keyboard('nm')
    expect((w.get('input[value="a"]').element as HTMLInputElement).checked).toBe(true)
    await user.keyboard('{ArrowDown}')
    expect((w.get('input[value="n"]').element as HTMLInputElement).checked).toBe(true)
    await user.keyboard('a')
    expect((w.get('input[value="a"]').element as HTMLInputElement).checked).toBe(true)
    w.unmount()
    host.remove()
})

it('does not send while busy or while discard confirmation is open', async () => {
    const user = userEvent.setup()
    const set = {questions: [{number: '1', title: 'Choose', body: 'Pick', options: [{letter: 'a', text: 'Alpha'}], recommendation: 'a', start: 0, end: 1}]}
    const w = mount(AgentComposer, {attachTo: document.body, props: {available: true, initialExpanded: true, set}})
    await w.vm.openAnswers()
    await w.setProps({sending: true})
    const panel = w.get('[aria-label="Answer questions"]').element as HTMLElement
    panel.focus()
    expect(document.activeElement).toBe(panel)
    await user.keyboard('{Enter}')
    expect(w.emitted('send-answers')).toBeUndefined()
    await w.setProps({sending: false})
    await user.click(w.get('[aria-label="Discard answers"]').element)
    panel.focus()
    expect(document.activeElement).toBe(panel)
    await user.keyboard('{Enter}')
    expect(w.emitted('send-answers')).toBeUndefined()
    expect(w.emitted('discard')).toBeUndefined()
    w.unmount()
})

it('Escape keeps answers during discard confirmation and restores answer focus', async () => {
    const user = userEvent.setup()
    const set = {questions: [{number: '1', title: 'Choose', body: 'Pick', options: [{letter: 'a', text: 'Alpha'}], recommendation: null, start: 0, end: 1}]}
    const w = mount(AgentComposer, {attachTo: document.body, props: {available: true, initialExpanded: true, draft: 'draft message', set}})
    await w.vm.openAnswers()
    await user.click(w.get('[aria-label="Discard answers"]').element)
    await user.keyboard('{Escape}')
    expect(w.find('[aria-label="Confirm discard answers"]').exists()).toBe(false)
    expect(w.find('[aria-label^="Send (Enter)"]').exists()).toBe(true)
    expect(document.activeElement).toBe(w.get('input[value="a"]').element)
    expect(w.emitted('discard')).toBeUndefined()
    await user.click(w.get('[aria-label="Write message"]').element)
    expect((w.get('.composer-controls textarea').element as HTMLTextAreaElement).value).toBe('draft message')
    w.unmount()
})

it('returns from a free-text note to its answer and preserves Shift+Enter newlines', async () => {
    const user = userEvent.setup()
    const set = {questions: [
        {number: '1', title: 'Choose', body: 'Pick', options: [{letter: 'a', text: 'Alpha'}], recommendation: 'a', start: 0, end: 1},
        {number: '2', title: 'Explain', body: 'Details?', options: [], recommendation: null, start: 2, end: 3},
    ]}
    const w = mount(AgentComposer, {attachTo: document.body, props: {available: true, initialExpanded: true, set}})
    await w.vm.openAnswers()
    await user.keyboard('{Enter}')
    const answer = w.get('textarea[placeholder="Type your answer…"]')
    await user.keyboard('first{Shift>}{Enter}{/Shift}second')
    expect((answer.element as HTMLTextAreaElement).value).toBe('first\nsecond')
    await user.click(w.get('button[aria-label="Optional note"]').element)
    expect(document.activeElement).toBe(w.get('textarea[data-answer-note]').element)
    await user.keyboard('{Escape}')
    expect(document.activeElement).toBe(answer.element)
    await user.keyboard('{Escape}{Shift>}{Enter}{/Shift}')
    expect(w.find('[aria-label="Show Q1 in conversation"]').exists()).toBe(true)
    w.unmount()
})

it('keeps focus and draft when a new source merges', async () => {
    const user = userEvent.setup()
    const first = {number: '1', title: 'First', body: 'Explain', options: [], recommendation: null, start: 0, end: 1, sourceId: 'one'}
    const second = {number: '2', title: 'Next', body: 'Choose', options: [{letter: 'a', text: 'Alpha'}], recommendation: null, start: 2, end: 3, sourceId: 'two'}
    const w = mount(AgentComposer, {attachTo: document.body, props: {available: true, initialExpanded: true, set: {questions: [first]}}})
    await w.vm.openAnswers()
    const field = w.get('textarea[placeholder="Type your answer…"]')
    await user.keyboard('draft')
    await w.setProps({set: {questions: [first, second]}})
    expect(document.activeElement).toBe(field.element)
    expect((field.element as HTMLTextAreaElement).value).toBe('draft')
    w.unmount()
})

it('does not programmatically focus text fields on coarse pointers', async () => {
    const original = window.matchMedia
    window.matchMedia = vi.fn().mockReturnValue({matches: true})
    const set = {questions: [{number: '1', title: 'First', body: 'Who?', options: [], recommendation: null, start: 0, end: 1}]}
    const w = mount(AgentComposer, {attachTo: document.body, props: {available: true, initialExpanded: true, set}})
    try {
        await w.vm.openAnswers()
        expect(document.activeElement).not.toBe(w.get('textarea').element)
        await w.get('[aria-label="Write message"]').trigger('click')
        expect(document.activeElement).not.toBe(w.get('.composer-controls textarea').element)
    } finally { w.unmount(); window.matchMedia = original }
})

it('supports notes, reverse navigation and escape without hijacking typed letters', async () => {
    const user = userEvent.setup()
    const set = {questions: [
        {number: '1', title: 'First', body: 'Choose', options: [{letter: 'a', text: 'Alpha'}, {letter: 'b', text: 'Beta'}], recommendation: 'a', start: 0, end: 1},
        {number: '2', title: 'Second', body: 'Explain', options: [], recommendation: null, start: 2, end: 3},
    ]}
    const w = mount(AgentComposer, {attachTo: document.body, props: {available: true, initialExpanded: true, set}})
    await w.vm.openAnswers()
    await user.click(w.get('button[aria-label="Optional note"]').element)
    const note = w.get('textarea[data-answer-note]')
    expect(document.activeElement).toBe(note.element)
    await user.keyboard('b')
    expect((note.element as HTMLInputElement).value).toBe('b')
    await user.keyboard('{Enter}')
    const answer = w.get('textarea[placeholder="Type your answer…"]')
    expect(document.activeElement).toBe(answer.element)
    await user.keyboard('owner{Enter}{Enter}')
    expect(w.emitted('send-answers')).toHaveLength(1)
    await user.keyboard('{Escape}')
    expect(w.find('[aria-label="Show Q2 in conversation"]').exists()).toBe(true)
    expect(document.activeElement).toBe(w.get('[aria-label="Answer questions"]').element)
    await user.keyboard('{Escape}')
    expect(document.activeElement).toBe(w.get('[aria-label^="Message agent,"]').element)
    w.unmount()
})
