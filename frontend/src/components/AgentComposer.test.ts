import {config, flushPromises, mount} from "@vue/test-utils"
config.global.stubs.DialogPortal = {template: "<slot />"}
import {beforeEach, describe, expect, it, vi} from "vitest"
import {nextTick, shallowRef} from "vue"
import {ANNOUNCEMENT} from "../announcement"
import {ICON_PATHS} from "./ui/material-symbols/paths"

beforeEach(() => localStorage.setItem("jailbee.composerExpanded", "1"))
import AgentComposer from "./AgentComposer.vue"

it('reopens at the earliest pending question after a delivered message and a new source', async () => {
    const question = {number: '2', title: 'Earlier', body: '', options: [], recommendation: null, start: 0, end: 1, sourceId: 'old'}
    const w = mount(AgentComposer, {props: {available: true, initialExpanded: true, set: {questions: [question]}}})
    try {
        await w.get('[aria-label="Write message"]').trigger('click')
        w.vm.freeMessageDelivered(['old'])
        await w.setProps({set: {questions: [question, {...question, number: '3', title: 'New', sourceId: 'new'}]}, openQuestion: 'new:3'})
        await flushPromises()
        expect(w.get('[aria-label="Answer questions"]').text()).toContain('Earlier')
    } finally { w.unmount() }
})

it.each(['clear', 'outside', 'docked drawer', 'focused drawer', 'modal', 'native modal'])('retries a new question after transcript confirmation with %s', async guard => {
    const old = {number: '2', title: 'Earlier', body: '', options: [], recommendation: null, start: 0, end: 1, sourceId: 'old'}
    const w = mount(AgentComposer, {attachTo: document.body, props: {available: true, initialExpanded: true, set: {questions: [old]}}})
    const surface = document.createElement(guard === 'native modal' ? 'dialog' : 'div')
    const outside = document.createElement('button')
    surface.append(outside)
    if (guard.includes('drawer') || guard === 'modal') surface.setAttribute('role', 'dialog')
    if (guard === 'modal') surface.setAttribute('aria-modal', 'true')
    if (guard === 'native modal') surface.setAttribute('open', '')
    document.body.append(surface)
    try {
        await w.get('[aria-label="Write message"]').trigger('click')
        await w.setProps({awaiting: true})
        w.vm.freeMessageDelivered(['old'])
        await w.setProps({set: {questions: [old, {...old, number: '3', title: 'New', sourceId: 'new'}]}, openQuestion: 'new:3'})
        const outsideFocused = guard === 'outside' || guard === 'focused drawer'
        if (outsideFocused) outside.focus()
        await w.setProps({awaiting: false})
        await flushPromises()
        if (outsideFocused || guard.endsWith('modal')) {
            if (outsideFocused) expect(document.activeElement).toBe(outside)
            expect(w.find('.composer-controls textarea').exists()).toBe(true)
            expect(w.get('[aria-label="Back to questions (2)"]').attributes('data-variant')).toBe('attention')
        } else {
            expect(w.get('[aria-label="Answer questions"]').isVisible()).toBe(true)
            expect(w.get('[aria-label="Answer questions"]').text()).toContain('Earlier')
        }
    } finally { w.unmount(); surface.remove() }
})

it('opens a new set arriving before the echo of an answer-only send', async () => {
    const old = {number: '1', title: 'First set', body: '', options: [{letter: 'a', text: 'Alpha'}], recommendation: 'a', start: 0, end: 1, sourceId: 'old'}
    const w = mount(AgentComposer, {attachTo: document.body, props: {available: true, initialExpanded: true, set: {questions: [old]}}})
    try {
        await w.get('[aria-label="Send (Enter)"]').trigger('click')
        await w.get('[aria-label="Press Enter again to send"]').trigger('click')
        expect(w.emitted('send-answers')).toEqual([['Q1: a']])
        await w.setProps({awaiting: true, set: null})
        const field = w.get<HTMLTextAreaElement>('.composer-controls textarea')
        field.element.focus()
        expect(field.element.value).toBe('')
        await w.setProps({set: {questions: [{...old, number: '2', title: 'New set', sourceId: 'new'}]}})
        w.vm.openDeferredAnswers()
        const panel = w.get('[aria-label="Answer questions"]')
        expect(panel.isVisible()).toBe(false)
        expect(w.get('[aria-label="Back to questions (1)"]').attributes('data-variant')).toBe('attention')

        await w.setProps({awaiting: false})
        await flushPromises()
        expect(panel.isVisible()).toBe(true)
        expect(panel.get('.question-title').text()).toContain('New set')
        expect(document.activeElement).toBe(panel.get('input[type="radio"]:checked').element)
    } finally { w.unmount() }
})

it.each([
    ['opening answers manually', false],
    ['opening answers manually', true],
    ['switching sessions', false],
    ['switching sessions', true],
] as const)('respects the shared step after %s (arrival already deferred: %s)', async (boundary, deferred) => {
    const old = {number: '1', title: 'Earlier', body: '', options: [], recommendation: null, start: 0, end: 1, sourceId: 'old'}
    const second = {...old, number: '2', title: 'Shared step'}
    const w = mount(AgentComposer, {attachTo: document.body, props: {available: true, initialExpanded: true, answerKey: 'session-a', set: {questions: [old, second]}, openQuestion: 'old:2'}})
    try {
        await w.get('[aria-label="Write message"]').trigger('click')
        w.vm.freeMessageDelivered(['old'])
        await w.get('.composer-controls textarea').setValue('Next draft')
        const arriving = {...old, number: '3', sourceId: 'arriving'}
        if (deferred) await w.setProps({set: {questions: [old, second, arriving]}})
        const panel = w.get('[aria-label="Answer questions"]')
        expect(panel.isVisible()).toBe(false)
        if (boundary === 'opening answers manually') {
            await w.get(`[aria-label="Back to questions (${deferred ? 3 : 2})"]`).trigger('click')
            expect(panel.get('.question-title').text()).toContain('Shared step')
            await w.get('[aria-label="Write message"]').trigger('click')
        } else {
            await w.setProps({answerKey: 'session-b', set: null, openQuestion: null})
        }
        await w.get('.composer-controls textarea').setValue('')
        const sourceId = boundary === 'switching sessions' ? 'other-session' : 'old'
        await w.setProps({set: {questions: [{...old, sourceId}, {...second, sourceId}, {...arriving, sourceId: 'later'}]}, openQuestion: `${sourceId}:2`})
        await flushPromises()
        const reopened = w.get('[aria-label="Answer questions"]')
        expect(reopened.isVisible()).toBe(true)
        expect(reopened.get('.question-title').text()).toContain('Shared step')
    } finally { w.unmount() }
})

it('keeps message mode when the current question streams an update', async () => {
    const question = {number: '1', title: 'Choose', body: '', options: [], recommendation: null, start: 0, end: 1, sourceId: 'old'}
    const w = mount(AgentComposer, {props: {available: true, initialExpanded: true, set: {questions: [question]}}})
    try {
        await w.get('[aria-label="Write message"]').trigger('click')
        await w.setProps({set: {questions: [{...question, body: 'More context'}]}})
        expect(w.find('.composer-controls textarea').exists()).toBe(true)
    } finally { w.unmount() }
})

it('sends only the free message when recommendations have not been accepted', async () => {
    const set = {questions: [{number: '1', title: 'Choose', body: '', options: [{letter: 'a', text: 'Alpha'}], recommendation: 'a', start: 0, end: 1}]}
    const w = mount(AgentComposer, {props: {available: true, initialExpanded: true, set}})
    try {
        await w.get('[aria-label="Write message"]').trigger('click')
        await w.get('.composer-controls textarea').setValue('Why?')
        await w.get('[aria-label="Send message"]').trigger('click')
        expect(w.emitted('send')).toEqual([['Why?']])
        expect(w.emitted('send-answers')).toBeUndefined()
        expect(w.text()).toContain('+ add answers to 1 question')
    } finally { w.unmount() }
})

it('respects an owner resetting a handled answer', async () => {
    const question = {number: '12', title: 'Choose', body: '', options: [{letter: 'a', text: 'Alpha'}, {letter: 'b', text: 'Beta'}], recommendation: 'a', start: 0, end: 1, sourceId: 'old', handled: false}
    const w = mount(AgentComposer, {props: {available: true, initialExpanded: true, set: {questions: [question]}, answers: [{value: 'a', note: ''}]}})
    try {
        await w.get('input[value="b"]').setValue()
        await w.setProps({set: {questions: [{...question, handled: false}]}, answers: [{value: 'a', note: ''}]})
        await w.get('[aria-label="Write message"]').trigger('click')
        await w.get('.composer-controls textarea').setValue('Why?')
        await w.get('[aria-label="Send message"]').trigger('click')
        expect(w.emitted('send')).toEqual([['Why?']])
        expect(w.emitted('send-answers')).toBeUndefined()
    } finally { w.unmount() }
})

it('includes an owner-handled recommendation in a message', async () => {
    const question = {number: '12', title: 'Choose', body: '', options: [{letter: 'a', text: 'Alpha'}], recommendation: 'a', start: 0, end: 1, handled: true}
    const w = mount(AgentComposer, {props: {available: true, initialExpanded: true, set: {questions: [question]}, answers: [{value: 'a', note: ''}]}})
    try {
        await w.get('[aria-label="Write message"]').trigger('click')
        await w.get('.composer-controls textarea').setValue('Why?')
        await w.get('[aria-label="Send message"]').trigger('click')
        expect(w.emitted('send-answers')).toEqual([['Q12: a\n\nWhy?']])
    } finally { w.unmount() }
})

it('includes a recommendation confirmed with Next in a message', async () => {
    const set = {questions: [
        {number: '1', title: 'First', body: '', options: [{letter: 'a', text: 'Alpha'}], recommendation: 'a', start: 0, end: 1},
        {number: '2', title: 'Second', body: '', options: [], recommendation: null, start: 1, end: 2},
    ]}
    const w = mount(AgentComposer, {props: {available: true, initialExpanded: true, set}})
    try {
        await w.vm.openAnswers()
        await w.get('[aria-label="Next (Enter)"]').trigger('click')
        await w.get('[aria-label="Write message"]').trigger('click')
        await w.get('.composer-controls textarea').setValue('Why?')
        await w.get('[aria-label="Send message"]').trigger('click')
        expect(w.emitted('send-answers')).toEqual([['Q1: a\n\nWhy?']])
        expect(w.emitted('send')).toBeUndefined()
    } finally { w.unmount() }
})

it('never silently includes unseen recommendations arriving during a draft', async () => {
    const set = {questions: [{number: '1', title: 'Choose', body: '', options: [{letter: 'a', text: 'Alpha'}], recommendation: 'a', start: 0, end: 1}]}
    const w = mount(AgentComposer, {props: {available: true, initialExpanded: true, draft: 'Why?'}})
    try {
        await w.setProps({set})
        await w.get('[aria-label="Send message"]').trigger('click')
        expect(w.emitted('send')).toEqual([['Why?']])
        expect(w.emitted('send-answers')).toBeUndefined()
        expect(w.text()).toContain('+ add answers to 1 question')
    } finally { w.unmount() }
})

it('requires two activations for a full answer set without a message draft', async () => {
    const set = {questions: [{number: '1', title: 'Choose', body: '', options: [{letter: 'a', text: 'Alpha'}], recommendation: 'a', start: 0, end: 1}]}
    const w = mount(AgentComposer, {props: {available: true, initialExpanded: true, set, answers: [{value: 'a', note: 'Reviewed'}]}})
    try {
        await w.get('[aria-label="Write message"]').trigger('click')
        await w.get('.composer-controls textarea').trigger('keydown', {key: 'Enter'})
        expect(w.emitted('send-answers')).toBeUndefined()
        await w.get('.composer-controls textarea').trigger('keydown', {key: 'Enter'})
        expect(w.emitted('send-answers')).toEqual([['Q1: a – Reviewed']])
    } finally { w.unmount() }
})

it.each(['outside', 'dialog'])('retains edited answers when new questions arrive with %s focus', async guard => {
    const question = {number: '1', title: 'Choose', body: '', options: [{letter: 'a', text: 'Alpha'}], recommendation: 'a', start: 0, end: 1, sourceId: 'old'}
    const w = mount(AgentComposer, {attachTo: document.body, props: {available: true, initialExpanded: true, set: {questions: [question]}, answers: [{value: 'a', note: 'Reviewed'}]}})
    const outside = document.createElement('button')
    if (guard === 'dialog') outside.setAttribute('role', 'dialog')
    document.body.append(outside)
    try {
        await w.get('[aria-label="Write message"]').trigger('click')
        outside.focus()
        await w.setProps({set: {questions: [question, {...question, number: '2', sourceId: 'new'}]}, answers: [{value: 'a', note: 'Reviewed'}, {value: 'a', note: ''}]})
        outside.remove()
        await w.get('.composer-controls textarea').setValue('Why?')
        await w.get('[aria-label="Send message"]').trigger('click')
        expect(w.emitted('send-answers')).toEqual([['Q1: a – Reviewed\n\nWhy?']])
    } finally { w.unmount(); outside.remove() }
})

it('does not accept recommendations through an automatic live opening', async () => {
    const question = {number: '1', title: 'Choose', body: '', options: [{letter: 'a', text: 'Alpha'}], recommendation: 'a', start: 0, end: 1}
    const w = mount(AgentComposer, {props: {available: true, initialExpanded: true}})
    try {
        await w.setProps({set: {questions: [question]}})
        await w.get('[aria-label="Write message"]').trigger('click')
        await w.get('.composer-controls textarea').setValue('Why?')
        await w.get('[aria-label="Send message"]').trigger('click')
        expect(w.emitted('send')).toEqual([['Why?']])
        expect(w.emitted('send-answers')).toBeUndefined()
    } finally { w.unmount() }
})

it('retains older edited answers when questions arrive while the composer is hidden', async () => {
    const question = {number: '1', title: 'Choose', body: '', options: [{letter: 'a', text: 'Alpha'}], recommendation: 'a', start: 0, end: 1, sourceId: 'old'}
    const w = mount(AgentComposer, {props: {available: true, initialExpanded: true, set: {questions: [question]}, answers: [{value: 'a', note: 'Reviewed'}]}})
    try {
        await w.get('[aria-label="Write message"]').trigger('click')
        await w.get('[aria-label="Hide composer"]').trigger('click')
        await w.setProps({set: {questions: [question, {...question, number: '2', sourceId: 'new'}]}, answers: [{value: 'a', note: 'Reviewed'}, {value: 'a', note: ''}]})
        await w.vm.focusMessage()
        await w.get('.composer-controls textarea').setValue('Why?')
        await w.get('[aria-label="Send message"]').trigger('click')
        expect(w.emitted('send-answers')).toEqual([['Q1: a – Reviewed\n\nWhy?']])
    } finally { w.unmount() }
})

it('sends an answer with a typed message after the question streams an update', async () => {
    const question = {number: '1', title: 'Choose', body: '', options: [], recommendation: null, start: 0, end: 1}
    const w = mount(AgentComposer, {props: {available: true, initialExpanded: true, set: {questions: [question]}}})
    try {
        await w.get('textarea').setValue('Team')
        await w.get('[aria-label="Write message"]').trigger('click')
        await w.get('.composer-controls textarea').setValue('Context')
        await w.setProps({set: {questions: [{...question, body: 'More context'}]}})
        expect(w.text()).toContain('+ answers to 1 question')
        await w.get('[aria-label="Send message"]').trigger('click')
        expect(w.emitted('send-answers')).toEqual([['Q1: Team\n\nContext']])
    } finally { w.unmount() }
})

it('sends from an actively edited answer panel after streamed question content changes', async () => {
    const question = {number: '1', title: 'Choose', body: '', options: [], recommendation: null, start: 0, end: 1, sourceId: 'old'}
    const w = mount(AgentComposer, {attachTo: document.body, props: {available: true, initialExpanded: true, set: {questions: [question]}}})
    try {
        w.get('textarea').element.focus()
        await w.get('textarea').setValue('Team')
        await w.setProps({set: {questions: [{...question, body: 'More context'}]}})
        await w.get('[aria-label="Send (Enter)"]').trigger('click')
        await w.get('[aria-label="Press Enter again to send"]').trigger('click')
        expect(w.emitted('send-answers')).toEqual([['Q1: Team']])
    } finally { w.unmount() }
})

it('retains explicit inclusion when only rendered option HTML arrives', async () => {
    const question = {number: '1', title: 'Choose', body: '', options: [{letter: 'a', text: 'Alpha'}], recommendation: 'a', start: 0, end: 1, sourceId: 'old'}
    const w = mount(AgentComposer, {props: {available: true, initialExpanded: true, set: {questions: [question]}, draft: 'Context'}})
    try {
        await w.vm.openAnswers()
        await w.get('input[value="a"]').trigger('click')
        await w.get('[aria-label="Write message"]').trigger('click')
        await w.setProps({set: {questions: [{...question, options: [{...question.options[0]!, html: '<p>Alpha</p>'}]}]}})
        await w.get('[aria-label="Send message"]').trigger('click')
        expect(w.emitted('send-answers')).toEqual([['Q1: a\n\nContext']])
    } finally { w.unmount() }
})

it('requires renewed review when question content changes under the same identity', async () => {
    const question = {number: '1', title: 'Choose', body: '', options: [{letter: 'a', text: 'Alpha'}], recommendation: 'a', start: 0, end: 1, sourceId: 'old'}
    const w = mount(AgentComposer, {props: {available: true, initialExpanded: true, set: {questions: [question]}, draft: 'Why?'}})
    try {
        await w.vm.openAnswers()
        await w.get('[aria-label="Write message"]').trigger('click')
        await w.setProps({set: {questions: [{...question, title: 'A different choice', options: [{letter: 'b', text: 'Beta'}], recommendation: 'b'}]}, answers: [{value: 'b', note: ''}]})
        await w.get('[aria-label="Send message"]').trigger('click')
        expect(w.emitted('send')).toEqual([['Why?']])
        expect(w.emitted('send-answers')).toBeUndefined()
    } finally { w.unmount() }
})

it('does not count a collapsed incoming panel as reviewed', async () => {
    const set = {questions: [{number: '1', title: 'Choose', body: '', options: [{letter: 'a', text: 'Alpha'}], recommendation: 'a', start: 0, end: 1}]}
    const w = mount(AgentComposer, {props: {available: true, initialExpanded: false}})
    try {
        await w.setProps({set})
        await w.vm.focusMessage()
        await w.get('.composer-controls textarea').setValue('Why?')
        await w.get('[aria-label="Send message"]').trigger('click')
        expect(w.emitted('send')).toEqual([['Why?']])
        expect(w.emitted('send-answers')).toBeUndefined()
    } finally { w.unmount() }
})

it('opts into untouched recommendations by opening answers from the add chip', async () => {
    const set = {questions: [{number: '1', title: 'Choose', body: '', options: [{letter: 'a', text: 'Alpha'}], recommendation: 'a', start: 0, end: 1}]}
    const w = mount(AgentComposer, {props: {available: true, initialExpanded: true, draft: 'Context'}})
    try {
        await w.setProps({set})
        await w.findAll('button').find(button => button.text() === '+ add answers to 1 question')!.trigger('click')
        expect(w.get('[aria-label="Answer questions"]').isVisible()).toBe(true)
        await w.get('input[value="a"]').trigger('click')
        await w.get('[aria-label="Write message"]').trigger('click')
        expect(w.text()).toContain('+ answers to 1 question')
        await w.get('[aria-label="Send message"]').trigger('click')
        expect(w.emitted('send-answers')).toEqual([['Q1: a\n\nContext']])
    } finally { w.unmount() }
})

it('retains edited notes and updates the chip when questions arrive during a draft', async () => {
    const question = {number: '1', title: 'Choose', body: '', options: [{letter: 'a', text: 'Alpha'}], recommendation: 'a', start: 0, end: 1, sourceId: 'old'}
    const w = mount(AgentComposer, {props: {available: true, initialExpanded: true, set: {questions: [question]}, answers: [{value: 'a', note: 'Reviewed'}], draft: 'Why?'}})
    try {
        await w.get('[aria-label="Write message"]').trigger('click')
        expect(w.text()).toContain('+ answers to 1 question')
        await w.setProps({set: {questions: [question, {...question, number: '2', sourceId: 'new'}]}, answers: [{value: 'a', note: 'Reviewed'}, {value: 'a', note: ''}]})
        expect(w.text()).toContain('+ answers to 1 question · 1 left open')
        await w.get('[aria-label="Send message"]').trigger('click')
        expect(w.emitted('send-answers')).toEqual([['Q1: a – Reviewed\n\nWhy?']])
    } finally { w.unmount() }
})

it('sends recommended answers and the message together from message mode', async () => {
    const set = {questions: [{number: '1', title: 'Choose', body: '', options: [{letter: 'a', text: 'Alpha'}], recommendation: 'a', start: 0, end: 1}]}
    const w = mount(AgentComposer, {props: {available: true, initialExpanded: true, set, draft: 'Context'}})
    await w.vm.openAnswers()
    await w.get('input[value="a"]').trigger('click')
    await w.get('[aria-label="Write message"]').trigger('click')
    expect(w.text()).toContain('+ answers to 1 question')
    await w.get('[aria-label="Send message"]').trigger('click')
    expect(w.emitted('send-answers')?.[0]).toEqual(['Q1: a\n\nContext'])
    w.unmount()
})

it('excludes answers without discarding them when the chip is removed', async () => {
    const set = {questions: [{number: '1', title: 'Choose', body: '', options: [{letter: 'a', text: 'Alpha'}], recommendation: 'a', start: 0, end: 1}]}
    const w = mount(AgentComposer, {props: {available: true, initialExpanded: true, set, draft: 'Context'}})
    await w.vm.openAnswers()
    await w.get('input[value="a"]').trigger('click')
    await w.get('[aria-label="Write message"]').trigger('click')
    await w.get('[aria-label="Remove answers from message"]').trigger('click')
    await w.get('[aria-label="Send message"]').trigger('click')
    expect(w.emitted('send')?.[0]).toEqual(['Context'])
    expect(w.emitted('send-answers')).toBeUndefined()
    await w.get('[aria-label="Back to questions (1)"]').trigger('click')
    expect((w.get('input[value="a"]').element as HTMLInputElement).checked).toBe(true)
    await w.get('[aria-label="Send (Enter)"]').trigger('click')
    await w.get('[aria-label="Press Enter again to send"]').trigger('click')
    expect(w.emitted('send-answers')?.[0]).toEqual(['Q1: a\n\nContext'])
    w.unmount()
})

it('restores excluded answers on Tab but not on a set rerender', async () => {
    const set = {questions: [{number: '1', title: 'Choose', body: '', options: [{letter: 'a', text: 'Alpha'}], recommendation: 'a', start: 0, end: 1}]}
    const w = mount(AgentComposer, {props: {available: true, initialExpanded: true, set, draft: 'Context'}})
    await w.vm.openAnswers()
    await w.get('input[value="a"]').trigger('click')
    await w.get('[aria-label="Write message"]').trigger('click')
    await w.get('[aria-label="Remove answers from message"]').trigger('click')
    await w.setProps({set: {...set}})
    expect(w.find('[aria-label="Remove answers from message"]').exists()).toBe(false)
    await w.get('textarea').trigger('keydown', {key: 'Tab'})
    await w.get('button[aria-label="Preview message"]').trigger('click')
    expect(w.get('[role="region"][aria-label="Outgoing message preview"] pre').text()).toBe('Q1: a\n\nContext')
    w.unmount()
})

it('sends handled partial answers from message mode without a warning', async () => {
    const set = {questions: [
        {number: '1', title: 'First', body: '', options: [{letter: 'a', text: 'Alpha'}], recommendation: 'a', start: 0, end: 1},
        {number: '2', title: 'Second', body: '', options: [], recommendation: null, start: 1, end: 2},
    ]}
    const w = mount(AgentComposer, {props: {available: true, initialExpanded: true, set, draft: 'Context'}})
    await w.get('input[value="a"]').trigger('click')
    await w.get('[aria-label="Write message"]').trigger('click')
    expect(w.text()).toContain('+ answers to 1 question · 1 left open')
    await w.get('[aria-label="Send message"]').trigger('click')
    expect(w.emitted('send-answers')?.[0]).toEqual(['Q1: a\n\nContext'])
    w.unmount()
})

it('previews and sends a combined partial answer from the answer panel', async () => {
    const set = {questions: [
        {number: '1', title: 'First', body: '', options: [{letter: 'a', text: 'Alpha'}], recommendation: 'a', start: 0, end: 1},
        {number: '2', title: 'Second', body: '', options: [], recommendation: null, start: 1, end: 2},
    ]}
    const w = mount(AgentComposer, {props: {available: true, initialExpanded: true, set, draft: 'Context'}})
    await w.get('[aria-label="Next (Enter)"]').trigger('click')
    await w.get('button[aria-label="Preview message"]').trigger('click')
    expect(w.get('[role="region"][aria-label="Outgoing message preview"] pre').text()).toBe('Q1: a\n\nContext')
    await w.get('[aria-label="Send (Enter): Answer this question first"]').trigger('click')
    expect(w.emitted('send-answers')).toBeUndefined()
    await w.get('[aria-label="1 of 2 answered — press again to send"]').trigger('click')
    expect(w.emitted('send-answers')?.[0]).toEqual(['Q1: a\n\nContext'])
    w.unmount()
})

it('disarms partial confirmation in the answer panel on Escape and busy changes', async () => {
    const set = {questions: [
        {number: '1', title: 'First', body: '', options: [{letter: 'a', text: 'Alpha'}], recommendation: 'a', start: 0, end: 1},
        {number: '2', title: 'Second', body: '', options: [], recommendation: null, start: 1, end: 2},
    ]}
    const w = mount(AgentComposer, {props: {available: true, initialExpanded: true, set, draft: 'Context'}})
    await w.get('[aria-label="Next (Enter)"]').trigger('click')
    const field = w.get('textarea')
    await field.trigger('keydown', {key: 'Enter'})
    await field.trigger('keydown', {key: 'Escape'})
    await field.trigger('keydown', {key: 'Enter'})
    expect(w.emitted('send-answers')).toBeUndefined()
    await w.setProps({sending: true})
    await w.setProps({sending: false})
    await field.trigger('keydown', {key: 'Enter'})
    expect(w.emitted('send-answers')).toBeUndefined()
    await field.trigger('keydown', {key: 'Enter'})
    expect(w.emitted('send-answers')).toHaveLength(1)
    w.unmount()
})

it.each([
    [{maxFileBytes: 2}, 'File exceeds upload size limit'],
    [{maxFiles: 0}, 'Too many files'],
    [{maxRequestBytes: 1}, 'Files and message exceed request size limit'],
])('explains answer-panel attachment refusal for %o', async (limits, reason) => {
    const set = {questions: [{number: '1', title: 'Choose', body: '', options: [{letter: 'a', text: 'Alpha'}], recommendation: 'a', start: 0, end: 1}]}
    const w = mount(AgentComposer, {props: {available: true, initialExpanded: true, set, uploadsEnabled: true, attachments: [new File(['log'], 'build.log')], ...limits}})
    try {
        await flushPromises()
        const send = w.get('.answer-panel .send-control button')
        expect(send.attributes('disabled')).toBeDefined()
        expect(send.attributes('aria-label')).toContain(reason)
        expect(w.get('.answer-panel [role="tooltip"]').text()).toBe(reason)
    } finally { w.unmount() }
})

it('lists attachments in the answer-panel preview', async () => {
    const set = {questions: [{number: '1', title: 'Choose', body: '', options: [{letter: 'a', text: 'Alpha'}], recommendation: 'a', start: 0, end: 1}]}
    const w = mount(AgentComposer, {props: {available: true, initialExpanded: true, set, uploadsEnabled: true, attachments: [new File(['log'], 'build.log')]}})
    try {
        await w.get('button[aria-label="Preview message"]').trigger('click')
        expect(w.get('[role="region"][aria-label="Outgoing message preview"]').text()).toContain('build.log')
    } finally { w.unmount() }
})

it('blocks answer sends when combined text exceeds the attachment request limit', async () => {
    const set = {questions: [{number: '1', title: 'Choose', body: '', options: [{letter: 'a', text: 'Alpha'}], recommendation: 'a', start: 0, end: 1}]}
    const file = new File(['x'], 'note.txt')
    const w = mount(AgentComposer, {props: {available: true, initialExpanded: true, set, draft: 'x'.repeat(2000), uploadsEnabled: true, attachments: [file], maxRequestBytes: 1000}})
    await flushPromises()
    expect(w.get('[aria-label="Send (Enter): Files and message exceed request size limit"]').attributes('disabled')).toBeDefined()
    await w.get('[aria-label="Send (Enter): Files and message exceed request size limit"]').trigger('click')
    expect(w.emitted('send-answers')).toBeUndefined()
    w.unmount()
})

it('reveals and announces the reason when Enter is blocked during a check', async () => {
    const announcement = shallowRef<{text: string} | null>(null)
    const w = mount(AgentComposer, {props: {available: true, initialExpanded: true, draft: 'Hello'}, global: {provide: {[ANNOUNCEMENT as symbol]: announcement}}})
    await w.setProps({available: false, checking: true, reason: 'Checking availability'})
    await w.get('textarea').trigger('keydown', {key: 'Enter'})
    expect(w.emitted('send')).toBeUndefined()
    expect(w.find('[role="tooltip"].is-open').exists()).toBe(true)
    expect(announcement.value?.text).toBe('Checking availability')
    w.unmount()
})

it('does not expose an unnamed group for a ready Send', () => {
    const w = mount(AgentComposer, {props: {available: true, initialExpanded: true, draft: 'Hello'}})
    expect(w.get('.send-control').attributes('role')).toBeUndefined()
    w.unmount()
})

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

it("shows a send error only on the send control, never under the field", () => {
    const w = mount(AgentComposer, {props: {available: true, initialExpanded: true, draft: 'Hi', error: 'No live session'}})
    expect(w.find('.message-field .ui-field-error').exists()).toBe(false)
    expect(w.find('[role="alert"]').exists()).toBe(false)
    expect(w.get('.send-control [role="tooltip"]').text()).toBe('No live session')
    expect(w.get('[aria-label="Send message"]').attributes('data-variant')).toBe('error')
})

it("opens a dialog on a touch tap of the errored send button and sends nothing", async () => {
    const w = mount(AgentComposer, {props: {available: true, initialExpanded: true, draft: 'Retry', error: 'No live session'}})
    const button = w.get('[aria-label="Send message"]')
    await button.trigger('pointerdown', {pointerType: 'touch'})
    await button.trigger('pointerup', {pointerType: 'touch'})
    await button.trigger('click')
    expect(w.emitted('send')).toBeUndefined()
    const dialog = w.get('[role="dialog"]')
    expect(dialog.text()).toContain('No live session')
    await w.get('[data-send-retry]').trigger('click')
    expect(w.emitted('send')).toEqual([['Retry']])
    expect(w.find('[role="dialog"]').exists()).toBe(false)
})

it("shows the error text once in the dialog and names its two close controls apart", async () => {
    const w = mount(AgentComposer, {props: {available: true, initialExpanded: true, draft: 'Retry', error: 'No live session'}})
    const button = w.get('[aria-label="Send message"]')
    await button.trigger('pointerdown', {pointerType: 'touch'})
    await button.trigger('click')
    const dialog = w.get('[role="dialog"]')
    expect(dialog.text().split('No live session').length - 1).toBe(1)
    const names = dialog.findAll('button').map(b => b.attributes('aria-label') ?? b.text())
    expect(names.filter(n => n === 'Close')).toHaveLength(1)
    expect(new Set(names).size).toBe(names.length)
})

it("closes the error dialog with Close without sending", async () => {
    const w = mount(AgentComposer, {props: {available: true, initialExpanded: true, draft: 'Retry', error: 'No live session'}})
    const button = w.get('[aria-label="Send message"]')
    await button.trigger('pointerdown', {pointerType: 'touch'})
    await button.trigger('click')
    await w.get('[data-send-close]').trigger('click')
    expect(w.find('[role="dialog"]').exists()).toBe(false)
    expect(w.emitted('send')).toBeUndefined()
})

it("clears the error dialog and state when the message is edited", async () => {
    const w = mount(AgentComposer, {props: {available: true, initialExpanded: true, draft: 'Retry', error: 'No live session'}})
    const button = w.get('[aria-label="Send message"]')
    await button.trigger('pointerdown', {pointerType: 'touch'})
    await button.trigger('click')
    expect(w.find('[role="dialog"]').exists()).toBe(true)
    await w.get('textarea').setValue('Edited')
    expect(w.find('[role="dialog"]').exists()).toBe(false)
    expect(button.attributes('data-variant')).not.toBe('error')
})

it("retries on a mouse click of the errored send button", async () => {
    const w = mount(AgentComposer, {props: {available: true, initialExpanded: true, draft: 'Retry', error: 'No live session'}})
    const button = w.get('[aria-label="Send message"]')
    await button.trigger('pointerdown', {pointerType: 'mouse'})
    await button.trigger('click')
    expect(w.emitted('send')?.[0]).toEqual(['Retry'])
    expect(w.find('[role="dialog"]').exists()).toBe(false)
})

it("gives the answer panel's last-step send icon-only with the same error behaviour", async () => {
    const set = {questions: [{number: '1', title: 'Choose', body: 'Pick', options: [{letter: 'a', text: 'Alpha'}, {letter: 'b', text: 'Beta'}], recommendation: 'a', start: 0, end: 1}]}
    const w = mount(AgentComposer, {props: {available: true, set, error: 'Agent busy'}})
    const button = w.get('[aria-label="Send (Enter)"]')
    expect(button.text()).toBe('')
    expect(button.find('svg').exists()).toBe(true)
    expect(w.get('[role="tooltip"]').text()).toBe('Agent busy')
    await button.trigger('pointerdown', {pointerType: 'touch'})
    await button.trigger('click')
    expect(w.emitted('send-answers')).toBeUndefined()
    expect(w.get('[role="dialog"]').text()).toContain('Agent busy')
    await w.get('[data-send-retry]').trigger('click')
    expect(w.emitted('send-answers')?.[0]).toEqual(['Q1: a'])
    await w.get('input[value="b"]').setValue()
    expect(w.find('[role="tooltip"]').exists()).toBe(false)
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
    const set = {questions: [{number: '1', title: 'Choose', body: 'Pick', options: [], recommendation: null, start: 0, end: 1}]}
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
    expect(w.text()).toContain("notes.txt (3 bytes)")
    await w.get('[aria-label="Send message"]').trigger('click')
    expect(w.emitted('send')?.[0]).toEqual([""])
    await w.get('[aria-label="Remove notes.txt"]').trigger('click')
    expect(w.emitted('update:attachments')?.[0]).toEqual([[]])
})

it('does not focus the message after delivery while a dialog is open', async () => {
    const w = mount(AgentComposer, {attachTo: document.body, props: {available: true, initialExpanded: true}})
    const dialog = document.createElement('div')
    dialog.setAttribute('role', 'dialog')
    document.body.append(dialog)
    try {
        expect(document.activeElement).toBe(document.body)
        await w.vm.focusMessageAfterDelivery()
        expect(document.activeElement).toBe(document.body)
    } finally { w.unmount(); dialog.remove() }
})

it('answer-side partial confirmation expires after five seconds', async () => {
    vi.useFakeTimers()
    const set = {questions: [
        {number: '1', title: 'First', body: '', options: [{letter: 'a', text: 'Alpha'}], recommendation: 'a', start: 0, end: 1},
        {number: '2', title: 'Second', body: '', options: [], recommendation: null, start: 1, end: 2},
    ]}
    const w = mount(AgentComposer, {props: {available: true, initialExpanded: true, set, draft: 'Context'}})
    try {
        await w.get('[aria-label="Next (Enter)"]').trigger('click')
        await w.get('[aria-label="Send (Enter): Answer this question first"]').trigger('click')
        await vi.advanceTimersByTimeAsync(5000)
        await w.get('[aria-label="Send (Enter): Answer this question first"]').trigger('click')
        expect(w.emitted('send-answers')).toBeUndefined()
        await w.get('[aria-label="1 of 2 answered — press again to send"]').trigger('click')
        expect(w.emitted('send-answers')).toHaveLength(1)
    } finally { w.unmount(); vi.useRealTimers() }
})

it('opens deferred questions after delivery clears the message draft', async () => {
    const q = {number: '1', title: 'Choose', body: '', options: [{letter: 'a', text: 'Alpha'}], recommendation: 'a', start: 0, end: 1, sourceId: 'old'}
    const w = mount(AgentComposer, {attachTo: document.body, props: {available: true, initialExpanded: true, set: {questions: [q]}, draft: 'Context'}})
    await w.get('[aria-label="Write message"]').trigger('click')
    await w.setProps({sending: true, set: {questions: [q, {...q, number: '2', sourceId: 'new'}]}})
    expect(w.find('.composer-controls').exists()).toBe(true)
    await w.setProps({sending: false, awaiting: true, draft: ''})
    w.vm.freeMessageDelivered(['old'])
    await w.setProps({awaiting: false})
    await flushPromises()
    expect(w.get('[aria-label="Answer questions"]').isVisible()).toBe(true)
    w.unmount()
})

it('includes answers when a new question automatically reopens an excluded set', async () => {
    const q = {number: '1', title: 'Choose', body: '', options: [{letter: 'a', text: 'Alpha'}], recommendation: 'a', start: 0, end: 1, sourceId: 'old'}
    const w = mount(AgentComposer, {attachTo: document.body, props: {available: true, initialExpanded: true, set: {questions: [q]}}})
    await w.vm.openAnswers()
    await w.get('input[value="a"]').trigger('click')
    await w.get('[aria-label="Write message"]').trigger('click')
    await w.get('[aria-label="Remove answers from message"]').trigger('click')
    await w.setProps({set: {questions: [q, {...q, number: '2', sourceId: 'new'}]}})
    await w.get('[aria-label="Next (Enter)"]').trigger('click')
    await w.get('[aria-label="Send (Enter)"]').trigger('click')
    await w.get('[aria-label="Press Enter again to send"]').trigger('click')
    expect(w.emitted('send-answers')?.[0]).toEqual(['Q1: a\nQ2: a'])
    w.unmount()
})

describe("incoming questions", () => {
    const question = {number: '1', title: 'Choose', body: 'Pick', options: [{letter: 'a', text: 'Alpha'}], recommendation: 'a', start: 0, end: 1, sourceId: 'one', older: false}
    it.each(['composing', 'DOM draft'])('preserves an uncommitted %s when questions arrive', async state => {
        const w = mount(AgentComposer, {attachTo: document.body, props: {available: true, initialExpanded: true}})
        try {
            const field = w.get<HTMLTextAreaElement>('.composer-controls textarea')
            field.element.focus()
            if (state === 'composing') await field.trigger('compositionstart')
            field.element.value = state === 'composing' ? '' : 'Ple'
            await w.setProps({set: {questions: [question]}})
            expect(w.find('.composer-controls textarea').exists()).toBe(true)
            expect(w.get('[aria-label="Back to questions (1)"]').attributes('data-variant')).toBe('attention')
            expect(document.activeElement).toBe(field.element)
        } finally { w.unmount() }
    })
    it('keeps message mode when a deferred draft is cleared by hand', async () => {
        const w = mount(AgentComposer, {attachTo: document.body, props: {available: true, initialExpanded: true, draft: 'Draft'}})
        try {
            w.get('textarea').element.focus()
            await w.setProps({set: {questions: [question]}})
            await w.get('textarea').setValue('')
            expect(w.find('.composer-controls textarea').exists()).toBe(true)
            expect(w.get('[aria-label="Back to questions (1)"]').attributes('data-variant')).toBe('attention')
            expect(document.activeElement).toBe(w.get('.composer-controls textarea').element)
        } finally { w.unmount() }
    })
    it('keeps a draft and emphasizes incoming questions', async () => {
        const w = mount(AgentComposer, {attachTo: document.body, props: {available: true, initialExpanded: true, draft: 'Draft'}})
        w.get('textarea').element.focus()
        await w.setProps({set: {questions: [question]}})
        expect(w.get('textarea').element.value).toBe('Draft')
        expect(w.get('[aria-label="Back to questions (1)"]').attributes('data-variant')).toBe('attention')
        await w.get('[aria-label="Back to questions (1)"]').trigger('click')
        await w.get('[aria-label="Write message"]').trigger('click')
        expect(w.get('[aria-label="Back to questions (1)"]').attributes('data-variant')).not.toBe('attention')
        w.unmount()
    })
    it.each(['dialog', 'outside'])('does not switch with %s focus guard', async guard => {
        const outside = document.createElement(guard === 'dialog' ? 'div' : 'button')
        if (guard === 'dialog') {
            outside.setAttribute('role', 'dialog')
            outside.setAttribute('aria-modal', 'true')
        }
        document.body.append(outside)
        const w = mount(AgentComposer, {attachTo: document.body, props: {available: true, initialExpanded: true}})
        if (guard === 'outside') outside.focus()
        else w.get('textarea').element.focus()
        await w.setProps({set: {questions: [question]}})
        expect(w.find('textarea').exists()).toBe(true)
        w.unmount()
        outside.remove()
    })
    it('keeps message mode when a question joins the same source while writing', async () => {
        const w = mount(AgentComposer, {attachTo: document.body, props: {available: true, initialExpanded: true, set: {questions: [question]}, answerKey: 'stable'}})
        await w.get('[aria-label="Write message"]').trigger('click')
        await w.setProps({set: {questions: [question, {...question, number: '2', title: 'Second'}]}})
        expect(w.find('.composer-controls textarea').exists()).toBe(true)
        w.unmount()
    })
    it('opens answers when the empty message field is focused', async () => {
        const w = mount(AgentComposer, {attachTo: document.body, props: {available: true, initialExpanded: true}})
        w.get('textarea').element.focus()
        await w.setProps({set: {questions: [question]}})
        expect(w.get('[aria-label="Answer questions"]').isVisible()).toBe(true)
        w.unmount()
    })
})

describe("agent composer", () => {
    it.each(['message', 'answer'])("uses the collapse symbol to hide %s mode without losing the draft", async mode => {
        const set = mode === 'answer' ? {questions: [{number: '1', title: 'Choose', body: 'Pick', options: [], recommendation: null, start: 0, end: 1}]} : undefined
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
        const w = mount(AgentComposer, {props: {available: true, set: {questions: [{...question, number: '1'}, {...question, number: '2'}]}}})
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
        const set = {questions: [{number: '1', title: "Deploy", body: "Choose", options: [], recommendation: null, start: 0, end: 1}]}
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
    it.each([[1, "1 pending question"], [2, "2 pending questions"]])("keeps the pending badge when the composer is hidden (%i)", async (count, label) => {
        const set = {questions: Array.from({length: count}, (_, i) => ({number: String(i + 1), title: "Deploy", body: "Choose", options: [], recommendation: null, start: 0, end: 1}))}
        const w = mount(AgentComposer, {attachTo: document.body, props: {available: true, set}})
        await w.get('[aria-label="Hide composer"]').trigger('click')
        expect(w.get('[aria-label="Answer questions"]').isVisible()).toBe(false)
        expect(w.find(`[aria-label="Message agent, ${label}"]`).exists()).toBe(true)
        expect(w.get('.badge').text()).toBe(String(count))
        await w.get(`[aria-label="Message agent, ${label}"]`).trigger('click')
        expect(w.get('[aria-label="Answer questions"]').isVisible()).toBe(true)
        expect(w.find('.composer-controls textarea').exists()).toBe(false)
        w.unmount()
    })
    it("sends answers and the message draft together", async () => {
        const set = {questions: [{number: '1', title: 'Choose', body: 'Pick', options: [{letter: 'a', text: 'Alpha'}], recommendation: 'a', start: 0, end: 1}]}
        const w = mount(AgentComposer, {props: {available: true, initialExpanded: true, set, draft: 'Unsent draft'}})
        await w.get('button[aria-label="Send (Enter)"]').trigger('click')
        await w.get('[aria-label="Press Enter again to send"]').trigger('click')
        expect(w.emitted('build-answers')).toHaveLength(1)
        expect(w.emitted('send-answers')?.[0]).toEqual(['Q1: a\n\nUnsent draft'])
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
    it("focuses the still-editable message field at once when opened while unavailable", async () => {
        const w = mount(AgentComposer, {attachTo: document.body, props: {available: false, reason: "Connecting", initialExpanded: false}})
        await w.get('[aria-label="Message agent"]').trigger('click')
        expect(w.get('textarea').attributes('disabled')).toBeUndefined()
        expect(document.activeElement).toBe(w.get('textarea').element)
        w.unmount()
    })
    it("focuses the message field once it is enabled after opening while a send is in flight", async () => {
        const w = mount(AgentComposer, {attachTo: document.body, props: {available: true, sending: true, initialExpanded: false}})
        await w.get('[aria-label="Message agent"]').trigger('click')
        expect(w.get('textarea').attributes('disabled')).toBeDefined()
        await w.setProps({sending: false})
        await nextTick()
        expect(document.activeElement).toBe(w.get('textarea').element)
        w.unmount()
    })
    it("leaves focus where the user moved it when the field is enabled later", async () => {
        const other = document.createElement('button')
        document.body.append(other)
        const w = mount(AgentComposer, {attachTo: document.body, props: {available: true, sending: true, initialExpanded: false}})
        await w.get('[aria-label="Message agent"]').trigger('click')
        other.focus()
        await w.setProps({sending: false})
        await nextTick()
        expect(document.activeElement).toBe(other)
        w.unmount()
        other.remove()
    })
    it("keeps focus on another composer control the user moved to while sending", async () => {
        const w = mount(AgentComposer, {attachTo: document.body, props: {available: true, sending: true, initialExpanded: false}})
        await w.get('[aria-label="Message agent"]').trigger('click')
        const hide = w.get<HTMLButtonElement>('[aria-label="Hide composer"]').element
        hide.focus()
        await w.setProps({sending: false})
        await nextTick()
        expect(document.activeElement).toBe(hide)
        w.unmount()
    })
    it("gives focus back to the field after it was briefly disabled by a send", async () => {
        const w = mount(AgentComposer, {attachTo: document.body, props: {available: true, initialExpanded: false}})
        await w.get('[aria-label="Message agent"]').trigger('click')
        const field = w.get('textarea').element
        expect(document.activeElement).toBe(field)
        await w.setProps({sending: true})
        // A disabled control loses focus; jsdom does not blur it on its own.
        field.blur()
        await w.setProps({sending: false})
        await nextTick()
        expect(document.activeElement).toBe(field)
        w.unmount()
    })
    it("does not take focus back after the user left the still-editable field while unavailable", async () => {
        const w = mount(AgentComposer, {attachTo: document.body, props: {available: true, initialExpanded: false}})
        await w.get('[aria-label="Message agent"]').trigger('click')
        const field = w.get('textarea').element
        expect(document.activeElement).toBe(field)
        await w.setProps({available: false})
        expect(field.disabled).toBe(false)
        expect(document.activeElement).toBe(field)
        // The user clicks into the page while chat is unavailable.
        field.blur()
        await w.setProps({available: true})
        await nextTick()
        expect(document.activeElement).toBe(document.body)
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
        await w.get('button[aria-label^="Send message"]').trigger("click")
        expect(w.emitted("send")?.[0]).toEqual(["first\nsecond"])
        await w.setProps({sending: true})
        expect(w.get('button[aria-label^="Send message"]').attributes("disabled")).toBeDefined()
        expect(w.get('button[aria-label^="Send message"]').attributes("aria-busy")).toBe("true")
    })
    it("locks the draft while waiting and exposes it to the parent", async () => {
        const w = mount(AgentComposer, {props: {available: true, draft: "first draft"}})
        await w.get("textarea").setValue("changed draft")
        await w.setProps({awaiting: true, status: "Waiting for transcript"})
        expect(w.get("textarea").attributes("readonly")).toBeDefined()
        expect(w.get("textarea").attributes("disabled")).toBeUndefined()
        expect(w.get('button[aria-label^="Send message"]').attributes("disabled")).toBeDefined()
        await w.get('button[aria-label^="Send message"]').trigger("click")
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
        expect(w.get("textarea").attributes("disabled")).toBeUndefined()
        expect(w.get('[role="tooltip"]').text()).toBe("Not permitted")
    })
    it('starts in the normal Send display while the initial connection is checking', async () => {
        vi.useFakeTimers()
        const w = mount(AgentComposer, {props: {available: false, checking: true, reason: 'Not connected — reconnecting…', draft: 'Keep me'}})
        try {
            const send = w.get('button[aria-label="Send message"]')
            expect(send.attributes('disabled')).toBeUndefined()
            expect(send.attributes('data-variant')).toBe('tonal')
            await vi.advanceTimersByTimeAsync(999)
            expect(send.attributes('disabled')).toBeUndefined()
            await vi.advanceTimersByTimeAsync(1)
            expect(send.attributes('disabled')).toBeDefined()
            expect(send.attributes('data-variant')).toBe('error')
        } finally { w.unmount(); vi.useRealTimers() }
    })
    it("keeps Send unchanged for checks under one second without sending during a check", async () => {
        vi.useFakeTimers()
        const w = mount(AgentComposer, {props: {available: true, draft: 'Keep me'}})
        try {
            const send = w.get('[aria-label="Send message"]')
            const before = send.attributes()
            await w.setProps({available: false, checking: true, reason: 'Checking availability'})
            await vi.advanceTimersByTimeAsync(999)
            expect(send.attributes()).toEqual(before)
            expect(w.find('[role="tooltip"]').exists()).toBe(false)
            expect(w.find('.ui-field-error').exists()).toBe(false)
            await send.trigger('click')
            await w.get('textarea').trigger('keydown', {key: 'Enter'})
            expect(w.emitted('send')).toBeUndefined()
            await w.setProps({available: true, checking: false})
            await vi.advanceTimersByTimeAsync(1001)
            expect(send.attributes()).toEqual(before)
        } finally { w.unmount(); vi.useRealTimers() }
    })
    it("shows the same unavailable reason on the answer panel's Send icon", () => {
        const set = {questions: [{number: '1', title: 'Choose', body: 'Pick', options: [{letter: 'a', text: 'Alpha'}], recommendation: 'a', start: 0, end: 1}]}
        const w = mount(AgentComposer, {props: {available: false, reason: 'Session not running', set}})
        const send = w.get('button[aria-label^="Send (Enter)"]')
        expect(send.attributes('disabled')).toBeDefined()
        expect(send.attributes('data-variant')).toBe('error')
        expect(send.text()).toBe('')
        expect(w.get('[role="tooltip"]').text()).toBe('Session not running')
        expect(w.find('.ui-field-error').exists()).toBe(false)
        w.unmount()
    })
    it("keeps answer Send unchanged during a brief check without arming or sending", async () => {
        vi.useFakeTimers()
        const set = {questions: [{number: '1', title: 'Choose', body: 'Pick', options: [{letter: 'a', text: 'Alpha'}], recommendation: 'a', start: 0, end: 1}]}
        const w = mount(AgentComposer, {props: {available: true, set}})
        try {
            const send = w.get('button[aria-label="Send (Enter)"]')
            const before = send.attributes()
            await w.setProps({available: false, checking: true, reason: 'Checking availability'})
            await vi.advanceTimersByTimeAsync(999)
            expect(send.attributes()).toEqual(before)
            await send.trigger('click')
            expect(w.find('[aria-label="Press Enter again to send"]').exists()).toBe(false)
            expect(w.emitted('send-answers')).toBeUndefined()
            await w.setProps({available: true, checking: false})
            expect(send.attributes()).toEqual(before)
        } finally { w.unmount(); vi.useRealTimers() }
    })
    it("shows a long check as a disabled error after one second and clears it on resolution", async () => {
        vi.useFakeTimers()
        const w = mount(AgentComposer, {props: {available: true, draft: 'Keep me'}})
        try {
            await w.setProps({available: false, checking: true, reason: 'Checking availability'})
            await vi.advanceTimersByTimeAsync(1000)
            const send = w.get('[aria-label="Send message"]')
            expect(send.attributes('disabled')).toBeDefined()
            expect(send.attributes('data-variant')).toBe('error')
            expect(w.get('[role="tooltip"]').text()).toBe('Checking availability')
            expect(w.find('.ui-field-error').exists()).toBe(false)
            await w.setProps({available: true, checking: false})
            expect(send.attributes('disabled')).toBeUndefined()
            expect(send.attributes('data-variant')).toBe('tonal')
            expect(w.find('[role="tooltip"]').exists()).toBe(false)
        } finally { w.unmount(); vi.useRealTimers() }
    })
    describe("when sending is unavailable", () => {
        const unavailable = {available: false, reason: "Agent chat is disabled", initialExpanded: true, draft: "keep this"}
        it("keeps the field editable and explains unavailability only on the disabled error Send icon", async () => {
            const w = mount(AgentComposer, {props: unavailable})
            const field = w.get("textarea")
            expect(field.attributes("disabled")).toBeUndefined()
            await field.setValue("typed while denied")
            expect(w.emitted("update:draft")?.at(-1)).toEqual(["typed while denied"])
            expect(w.get('button[aria-label^="Send message"]').attributes("disabled")).toBeDefined()
            expect(w.find(".ui-field-error").exists()).toBe(false)
            expect(field.attributes("aria-invalid")).toBeUndefined()
            const send = w.get('[aria-label="Send message"]')
            expect(send.attributes('data-variant')).toBe('error')
            expect(send.text()).toBe('')
            expect(w.get('[role="tooltip"]').attributes('id')).toBe(send.attributes('aria-describedby'))
            expect(w.get('[role="tooltip"]').text()).toBe('Agent chat is disabled')
            await field.trigger("keydown", {key: "Enter"})
            expect(w.emitted("send")).toBeUndefined()
        })
        it('keeps a touch explanation open when its reason changes', async () => {
            const w = mount(AgentComposer, {props: unavailable})
            await w.get('.send-control').trigger('pointerup', {pointerType: 'touch'})
            await w.setProps({reason: 'Session not running'})
            expect(w.get('[role="tooltip"]').text()).toBe('Session not running')
            expect(w.get('[role="tooltip"]').classes()).toContain('is-open')
            w.unmount()
        })
        it("makes the disabled reason reachable by touch without offering retry", async () => {
            const w = mount(AgentComposer, {props: unavailable})
            const control = w.get('.send-control')
            await control.trigger('pointerdown', {pointerType: 'touch'})
            await control.trigger('pointerup', {pointerType: 'touch'})
            expect(w.get('[role="tooltip"]').classes()).toContain('is-open')
            expect(w.find('[role="dialog"]').exists()).toBe(false)
            expect(w.emitted('send')).toBeUndefined()
            await control.trigger('keydown', {key: 'Escape'})
            expect(w.get('[role="tooltip"]').classes()).not.toContain('is-open')
            await control.trigger('pointerup', {pointerType: 'touch'})
            document.body.dispatchEvent(new Event('pointerdown', {bubbles: true}))
            await nextTick()
            expect(w.get('[role="tooltip"]').classes()).not.toContain('is-open')
            await control.trigger('focusin')
            expect(w.get('[role="tooltip"]').classes()).toContain('is-open')
            await control.trigger('focusout')
            expect(w.get('[role="tooltip"]').classes()).not.toContain('is-open')
            w.unmount()
        })
        it("copies the draft with the Copy button", async () => {
            const writeText = vi.fn(async () => undefined)
            Object.defineProperty(navigator, "clipboard", {configurable: true, value: {writeText}})
            const w = mount(AgentComposer, {props: unavailable})
            const copy = w.get('[aria-label="Copy message"]')
            expect(copy.classes()).toContain("icon-button")
            expect(copy.text()).toBe("")
            expect(copy.attributes("title")).toBe("Copy message")
            expect(copy.get("path").attributes("d")).toBe(ICON_PATHS["content-copy"])
            await copy.trigger("click")
            expect(writeText).toHaveBeenCalledWith("keep this")
        })
        it("announces that the draft was copied", async () => {
            Object.defineProperty(navigator, "clipboard", {configurable: true, value: {writeText: vi.fn(async () => undefined)}})
            const w = mount(AgentComposer, {props: unavailable})
            await w.get('[aria-label="Copy message"]').trigger("click")
            await flushPromises()
            expect(w.get(".copy-status").text()).toBe("Copied")
            expect(w.get(".copy-status").attributes("role")).toBe("status")
        })
        it("selects the draft and says so when the clipboard is refused", async () => {
            Object.defineProperty(navigator, "clipboard", {configurable: true, value: {writeText: vi.fn(async () => { throw new Error("denied") })}})
            const w = mount(AgentComposer, {props: unavailable, attachTo: document.body})
            await w.get('[aria-label="Copy message"]').trigger("click")
            await flushPromises()
            const field = w.get("textarea").element as HTMLTextAreaElement
            expect(document.activeElement).toBe(field)
            expect([field.selectionStart, field.selectionEnd]).toEqual([0, field.value.length])
            expect(w.get(".copy-status").text()).toContain("Copy failed")
            w.unmount()
        })
        it("disables Copy for an empty draft", () => {
            const w = mount(AgentComposer, {props: {...unavailable, draft: ""}})
            expect(w.get('[aria-label="Copy message"]').attributes("disabled")).toBeDefined()
        })
        it("shows neither the reason nor Copy while sending is available", () => {
            const w = mount(AgentComposer, {props: {available: true, initialExpanded: true, draft: "x"}})
            expect(w.find(".ui-field-error").exists()).toBe(false)
            expect(w.find('[aria-label="Copy message"]').exists()).toBe(false)
        })
        it("still disables the field while a send is in flight", () => {
            const w = mount(AgentComposer, {props: {available: true, sending: true, initialExpanded: true, draft: "x"}})
            expect(w.get("textarea").attributes("disabled")).toBeDefined()
        })
    })
})

it("reports the visible current question when the active source changes", async () => {
    const first = {number: '1', title: 'First', body: 'Pick', options: [], recommendation: null, start: 0, end: 1, sourceId: 'one', older: false}
    const w = mount(AgentComposer, {props: {available: true, initialExpanded: true, set: {questions: [first, {...first, number: '2'}]}}})
    await w.vm.$nextTick()
    await w.vm.$nextTick()
    expect(w.emitted('answer-visible')?.at(-1)).toEqual([0])
    await w.get('[aria-label="Next (Enter)"]').trigger('click')
    await w.setProps({set: {questions: [{...first, older: true}, {...first, number: '2', sourceId: 'two'}]}})
    await w.vm.$nextTick()
    expect(w.emitted('answer-visible')?.at(-1)).toEqual([0])
    w.unmount()
})

it("renders its strip slot first, on the panel's top edge, expanded or collapsed", async () => {
    const w = mount(AgentComposer, {props: {available: true, initialExpanded: true}, slots: {strip: '<i class="strip-probe" />'}})
    expect(w.get(".composer").element.firstElementChild!.classList.contains("composer-strip")).toBe(true)
    expect(w.find(".composer-strip .strip-probe").exists()).toBe(true)
    localStorage.setItem("jailbee.composerExpanded", "0")
    const collapsed = mount(AgentComposer, {props: {available: true, initialExpanded: false}, slots: {strip: '<i class="strip-probe" />'}})
    expect(collapsed.find(".composer.collapsed .composer-strip .strip-probe").exists()).toBe(true)
})
