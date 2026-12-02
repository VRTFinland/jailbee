import {mount} from '@vue/test-utils'
import {expect, it} from 'vitest'
import CommandQuestion from './CommandQuestion.vue'

it('renders prompt titles/defaults and emits the choice id, never its title', async () => {
    const wrapper = mount(CommandQuestion, {props: {prompt: {id: 1, kind: 'choose_one', question: 'Merge into?', options: [{id: 'target-1', title: 'Development', label: 'dev'}], default: 'target-1'}}})
    expect(wrapper.text()).toContain('Merge into?')
    expect(wrapper.text()).toContain('Development')
    expect(wrapper.get('input').element).toHaveProperty('checked', true)
    await wrapper.get('form').trigger('submit')
    expect(wrapper.emitted('answer')).toEqual([['target-1']])
})

const submitLabels = (wrapper: ReturnType<typeof mount>) => wrapper.findAll('button').map(b => b.text())

it.each(['text', 'secret', 'choose_one', 'choose_many'] as const)('labels the submit button OK for a %s prompt, never Answer', kind => {
    const wrapper = mount(CommandQuestion, {props: {prompt: {id: 1, kind, question: 'Q?', options: [{id: 'a', title: 'A', label: 'a'}], default: kind === 'choose_one' ? 'a' : undefined}}})
    expect(wrapper.get('button[type="submit"]').text()).toBe('OK')
    expect(submitLabels(wrapper)).not.toContain('Answer')
})

it('renders multiline detail separately from the answer buttons', () => {
    const wrapper = mount(CommandQuestion, {props: {prompt: {id: 1, kind: 'confirm', question: 'Publish?', options: [], detail: 'CREATE issue: Example\nCOMMENT issue: Follow up'}}})
    const detail = wrapper.get('[role="region"][aria-label="Question details"]')
    expect(detail.text()).toContain('CREATE issue: Example\nCOMMENT issue: Follow up')
    expect(detail.find('button').exists()).toBe(false)
    expect(submitLabels(wrapper)).toEqual(['Later', 'Cancel', 'No', 'Yes'])
})

it('answers a confirmation with Yes and No buttons', async () => {
    const wrapper = mount(CommandQuestion, {props: {prompt: {id: 1, kind: 'confirm', question: 'Destroy sample?', options: []}}})
    expect(submitLabels(wrapper)).toEqual(['Later', 'Cancel', 'No', 'Yes'])
    expect(wrapper.find('input[type="radio"]').exists()).toBe(false)
    await wrapper.get('button[data-answer="yes"]').trigger('click')
    await wrapper.get('button[data-answer="no"]').trigger('click')
    expect(wrapper.emitted('answer')).toEqual([[true], [false]])
})

it('disables Yes and No when the question cannot be answered here', () => {
    const wrapper = mount(CommandQuestion, {props: {prompt: {id: 1, kind: 'confirm', question: 'Sure?', options: []}, canAnswer: false}})
    expect(wrapper.get('button[data-answer="yes"]').attributes('disabled')).toBeDefined()
    expect(wrapper.get('button[data-answer="no"]').attributes('disabled')).toBeDefined()
})

const branches = ['develop', 'main', 'release/2.1']
const textPrompt = (extra: Record<string, unknown>) => ({id: 2, kind: 'text' as const, question: 'Base branch (current: main)', options: [], ...extra})

it('shows suggestions in a combobox that filters on input and fills the field when picked', async () => {
    const wrapper = mount(CommandQuestion, {props: {prompt: textPrompt({completions: branches})}, attachTo: document.body})
    const input = wrapper.get('input[role="combobox"]')
    await input.trigger('focus')
    expect(wrapper.findAll('[role="option"]').map(o => o.text())).toEqual(branches)
    await input.setValue('ELE')
    expect(wrapper.findAll('[role="option"]').map(o => o.text())).toEqual(['release/2.1'])
    await wrapper.get('[role="option"]').trigger('click')
    expect((input.element as HTMLInputElement).value).toBe('release/2.1')
    await wrapper.get('form').trigger('submit')
    expect(wrapper.emitted('answer')).toEqual([['release/2.1']])
    wrapper.unmount()
})

it('moves through suggestions with the arrow keys and picks with Enter', async () => {
    const wrapper = mount(CommandQuestion, {props: {prompt: textPrompt({completions: branches})}, attachTo: document.body})
    const input = wrapper.get('input[role="combobox"]')
    await input.trigger('keydown', {key: 'ArrowDown'})
    await input.trigger('keydown', {key: 'ArrowDown'})
    expect(input.attributes('aria-activedescendant')).toBe(wrapper.findAll('[role="option"]')[1]!.attributes('id'))
    await input.trigger('keydown', {key: 'Enter'})
    expect((input.element as HTMLInputElement).value).toBe('main')
    expect(wrapper.emitted('answer')).toBeUndefined()
    wrapper.unmount()
})

it('accepts only a suggestion when the command requires one', async () => {
    const wrapper = mount(CommandQuestion, {props: {prompt: textPrompt({completions: branches, must_match: true})}})
    const input = wrapper.get('input[role="combobox"]')
    await input.setValue('nope')
    expect(wrapper.get('[role="alert"]').text()).toBe('Choose one of the suggestions')
    expect(wrapper.get('button[type="submit"]').attributes('disabled')).toBeDefined()
    await wrapper.get('form').trigger('submit')
    expect(wrapper.emitted('answer')).toBeUndefined()
    await input.setValue('main')
    expect(wrapper.get('button[type="submit"]').attributes('disabled')).toBeUndefined()
    await wrapper.get('form').trigger('submit')
    expect(wrapper.emitted('answer')).toEqual([['main']])
})

it('keeps a plain text field for a prompt without suggestions or with free text', async () => {
    const plain = mount(CommandQuestion, {props: {prompt: textPrompt({})}})
    expect(plain.find('[role="combobox"]').exists()).toBe(false)
    const free = mount(CommandQuestion, {props: {prompt: textPrompt({completions: branches})}})
    await free.get('input').setValue('anything')
    await free.get('form').trigger('submit')
    expect(free.emitted('answer')).toEqual([['anything']])
})
