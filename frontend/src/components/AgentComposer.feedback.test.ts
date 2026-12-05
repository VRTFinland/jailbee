import {mount} from '@vue/test-utils'
import {expect, it} from 'vitest'
import AgentComposer from './AgentComposer.vue'

const set = {questions: [{number: '1', title: 'Choose', body: 'Pick', options: [{letter: 'a', text: 'Alpha'}], recommendation: 'a', start: 0, end: 1}]}

it.each(['message', 'answer'])('shows delivery phases without extra text in %s mode', async mode => {
    const w = mount(AgentComposer, {props: {available: true, initialExpanded: true, draft: 'Hello', set: mode === 'answer' ? set : undefined}})
    const control = () => w.get('.send-control')
    const button = () => control().get('button')
    expect(control().find('.spinner').exists()).toBe(false)
    for (const [sending, awaiting, phase] of [[true, false, 'Sending…'], [false, true, 'Waiting for transcript']] as const) {
        await w.setProps({sending, awaiting})
        expect(control().find('.spinner').exists()).toBe(true)
        expect(button().find('svg').exists()).toBe(false)
        expect(button().attributes('aria-busy')).toBe('true')
        expect(button().attributes('aria-label')).toContain(phase)
        expect(button().text()).toBe('')
        await control().trigger('mouseenter')
        expect(control().get('[role="tooltip"]').text()).toBe(phase)
        expect(control().get('[role="tooltip"]').classes()).toContain('is-open')
    }
    await w.setProps({sending: false, awaiting: false})
    expect(control().find('.spinner').exists()).toBe(false)
    expect(button().find('svg').exists()).toBe(true)
    expect(button().attributes('aria-busy')).toBeUndefined()
    w.unmount()
})
