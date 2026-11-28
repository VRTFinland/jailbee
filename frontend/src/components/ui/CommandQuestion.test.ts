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
