import {mount} from '@vue/test-utils'
import userEvent from '@testing-library/user-event'
import {expect, it} from 'vitest'
import AgentComposer from './AgentComposer.vue'

it('focuses the recommended option when answers open', async () => {
    const user = userEvent.setup()
    const set = {questions: [{number: 1, title: 'Choose', body: 'Pick one', options: [{letter: 'a', text: 'Alpha'}, {letter: 'b', text: 'Beta'}], recommendation: 'b', start: 0, end: 1}]}
    const w = mount(AgentComposer, {attachTo: document.body, props: {available: true, initialExpanded: true, set}})
    await user.click(w.get('[aria-label="Expand answers"]').element)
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
    expect(w.find('[aria-label="Send answers"]').exists()).toBe(true)
    await user.keyboard('{Enter}')
    expect(w.emitted('send-answers')).toBeTruthy()
    w.unmount()
})

it('accepts yes and escapes from a note to the option then folds', async () => {
    const user = userEvent.setup()
    const set = {questions: [{number: 1, title: 'Confirm', body: 'Proceed', options: [], recommendation: 'yes', start: 0, end: 1}]}
    const w = mount(AgentComposer, {attachTo: document.body, props: {available: true, initialExpanded: true, set}})
    await user.click(w.get('[aria-label="Expand answers"]').element)
    await user.keyboard('y')
    expect((w.get('input[value="yes"]').element as HTMLInputElement).checked).toBe(true)
    await user.tab()
    await user.keyboard('{Escape}')
    expect(document.activeElement).toBe(w.get('input[value="yes"]').element)
    await user.keyboard('{Escape}')
    expect(w.find('[aria-label="Expand answers"]').exists()).toBe(true)
    w.unmount()
})

it('reserves e-ink page letters while accepting other options', async () => {
    const user = userEvent.setup()
    const host = document.createElement('div')
    host.dataset.profile = 'eink'
    document.body.append(host)
    const set = {questions: [{number: 1, title: 'Choose', body: 'Pick', options: [{letter: 'a', text: 'Alpha'}, {letter: 'n', text: 'North'}, {letter: 'm', text: 'More'}], recommendation: 'a', start: 0, end: 1}]}
    const w = mount(AgentComposer, {attachTo: host, props: {available: true, initialExpanded: true, set}})
    await user.click(w.get('[aria-label="Expand answers"]').element)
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
    const set = {questions: [{number: 1, title: 'Choose', body: 'Pick', options: [{letter: 'a', text: 'Alpha'}], recommendation: 'a', start: 0, end: 1}]}
    const w = mount(AgentComposer, {attachTo: document.body, props: {available: true, initialExpanded: true, set}})
    await user.click(w.get('[aria-label="Expand answers"]').element)
    await user.keyboard('{Enter}')
    await w.setProps({sending: true})
    await user.keyboard('{Enter}')
    expect(w.emitted('send-answers')).toBeUndefined()
    await w.setProps({sending: false})
    await user.click(w.get('[aria-label="Discard answers"]').element)
    await user.keyboard('{Enter}')
    expect(w.emitted('send-answers')).toBeUndefined()
    expect(w.emitted('discard')).toBeUndefined()
    w.unmount()
})

it('does not submit a message from the note during discard confirmation', async () => {
    const user = userEvent.setup()
    const set = {questions: [{number: 1, title: 'Choose', body: 'Pick', options: [{letter: 'a', text: 'Alpha'}], recommendation: null, start: 0, end: 1}]}
    const w = mount(AgentComposer, {attachTo: document.body, props: {available: true, initialExpanded: true, draft: 'draft message', set}})
    await user.click(w.get('[aria-label="Expand answers"]').element)
    await user.click(w.get('[aria-label="Discard answers"]').element)
    await user.click(w.get('input:not([type="radio"])').element)
    await user.keyboard('{Enter}')
    expect(w.emitted('send')).toBeUndefined()
    expect((w.get('textarea').element as HTMLTextAreaElement).value).toBe('draft message')
    w.unmount()
})

it('returns from an unanswered summary using Shift+Enter', async () => {
    const user = userEvent.setup()
    const set = {questions: [{number: 1, title: 'Choose', body: 'Pick', options: [{letter: 'a', text: 'Alpha'}], recommendation: null, start: 0, end: 1}]}
    const w = mount(AgentComposer, {attachTo: document.body, props: {available: true, initialExpanded: true, set}})
    await user.click(w.get('[aria-label="Expand answers"]').element)
    await user.keyboard('{Enter}')
    expect((w.get('[aria-label="Send answers"]').element as HTMLButtonElement).disabled).toBe(true)
    await user.keyboard('{Shift>}{Enter}{/Shift}')
    expect(document.activeElement).toBe(w.get('input[value="a"]').element)
    w.unmount()
})

it('keeps focus and draft when a new source merges', async () => {
    const user = userEvent.setup()
    const first = {number: 1, title: 'First', body: 'Explain', options: [], recommendation: null, start: 0, end: 1, sourceId: 'one'}
    const second = {number: 2, title: 'Next', body: 'Choose', options: [{letter: 'a', text: 'Alpha'}], recommendation: null, start: 2, end: 3, sourceId: 'two'}
    const w = mount(AgentComposer, {attachTo: document.body, props: {available: true, initialExpanded: true, set: {questions: [first]}}})
    await user.click(w.get('[aria-label="Expand answers"]').element)
    const field = w.get('textarea[placeholder^="Enter for next"]')
    await user.keyboard('draft')
    await w.setProps({set: {questions: [first, second]}})
    expect(document.activeElement).toBe(field.element)
    expect((field.element as HTMLTextAreaElement).value).toBe('draft')
    w.unmount()
})

it('supports notes, reverse navigation and escape without hijacking typed letters', async () => {
    const user = userEvent.setup()
    const set = {questions: [
        {number: 1, title: 'First', body: 'Choose', options: [{letter: 'a', text: 'Alpha'}, {letter: 'b', text: 'Beta'}], recommendation: 'a', start: 0, end: 1},
        {number: 2, title: 'Second', body: 'Explain', options: [], recommendation: null, start: 2, end: 3},
    ]}
    const w = mount(AgentComposer, {attachTo: document.body, props: {available: true, initialExpanded: true, set}})
    await user.click(w.get('[aria-label="Expand answers"]').element)
    await user.tab()
    const note = w.get('input:not([type="radio"])')
    expect(document.activeElement).toBe(note.element)
    await user.keyboard('b')
    expect((note.element as HTMLInputElement).value).toBe('b')
    await user.keyboard('{Enter}')
    const answer = w.get('textarea[placeholder^="Enter for next"]')
    expect(document.activeElement).toBe(answer.element)
    await user.keyboard('owner{Enter}')
    expect(w.find('[aria-label="Send answers"]').exists()).toBe(true)
    await user.keyboard('{Shift>}{Enter}{/Shift}')
    expect(document.activeElement).toBe(w.get('textarea[placeholder^="Enter for next"]').element)
    await user.keyboard('{Escape}')
    expect(w.find('[aria-label="Fold answers"]').exists()).toBe(true)
    expect(document.activeElement).toBe(w.get('[aria-label="Answer questions"]').element)
    await user.keyboard('{Escape}')
    expect(w.find('[aria-label="Expand answers"]').exists()).toBe(true)
    w.unmount()
})
