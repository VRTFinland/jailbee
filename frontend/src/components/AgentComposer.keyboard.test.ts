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
    expect(w.find('[aria-label="Expand answers"]').exists()).toBe(true)
    w.unmount()
})
