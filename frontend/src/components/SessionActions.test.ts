import {containerMenuItems, menuLabel} from "../test-data/contextMenus"
import {config, flushPromises, mount} from '@vue/test-utils'
import {MENU_SECTIONS} from "../test-fixtures"
import {getByRole} from '@testing-library/dom'
import {afterEach, expect, it} from 'vitest'
import {createMemoryHistory, createRouter} from 'vue-router'
import {DASHBOARD, Dashboard} from '../dashboard'
import {PROTOCOL_VERSION, type ClientMessage} from '../protocol'
import type {SocketHandlers} from '../socket'
import {reloadSettings} from '../settings'
import ContainerActions from './ContainerActions.vue'
import QuickSettings from './QuickSettings.vue'
import CommandQuestions from './CommandQuestions.vue'

config.global.stubs.DialogPortal = {template: '<slot />'}
afterEach(() => { document.body.innerHTML = '' })

it('keeps container commands on the compact card and displays their shared confirmation', async () => {
    reloadSettings()
    let handlers!: SocketHandlers
    const sent: ClientMessage[] = []
    const dashboard = new Dashboard(h => { handlers = h; return {start() {}, stop() {}, send: message => { sent.push(message) }} })
    dashboard.start()
    const items = [
        {id: 'opaque-stop', label: 'Stop', section: '', danger: true},
        {id: 'opaque-restart', label: 'Restart', section: '', danger: false},
    ]
    handlers.onMessage({type: 'action_menus', v: PROTOCOL_VERSION, disabled: false, sections: MENU_SECTIONS, containers: {box: containerMenuItems('box', 'alpha', items)}})
    dashboard.state.view = {seq: 1, gathered_at: '', columns: [], repos: [{prefix: 'alpha', containers: [{name: 'box', short_name: 'box', state: 'Running', phase: null, cells: ['box']}]}]} as never
    const router = createRouter({history: createMemoryHistory(), routes: [{path: '/', component: {template: '<div />'}}, {path: '/containers/:name', name: 'container', component: {template: '<div />'}}]})
    await router.push('/')
    const wrapper = mount({components: {ContainerActions, QuickSettings, CommandQuestions}, template: '<ContainerActions name="box" /><QuickSettings context="session" container="box" /><CommandQuestions />'}, {attachTo: document.body, global: {plugins: [router], provide: {[DASHBOARD]: dashboard}}})
    try {
        await wrapper.get('[aria-label="Actions for box"]').trigger('click')
        await flushPromises()
        const cardLabels = [...document.querySelectorAll('[role="menuitem"]')].map(el => menuLabel(el))
        expect(cardLabels).toEqual(['Stop', 'Restart', 'Repository', 'Global'])
        ;(getByRole(document.body, 'menuitem', {name: 'Stop'}) as HTMLElement).click()
        await flushPromises()
        const cardRequest = sent.find(message => message.type === 'run_menu_item')!
        expect(cardRequest).toMatchObject({type: 'run_menu_item', item_id: 'opaque-stop'})
        await wrapper.get('button.quick-trigger').trigger('click')
        const labels = wrapper.findAll('.quick-panel button').map(button => menuLabel(button.element)).filter(label => cardLabels.includes(label))
        expect(labels).toEqual([])
        await wrapper.get('.compact-context button[aria-label^="Actions for box"]').trigger('click')
        await flushPromises()
        ;(getByRole(document.body, 'menuitem', {name: 'Stop'}) as HTMLElement).click()
        await flushPromises()
        expect(wrapper.find('.quick-panel').exists()).toBe(false)
        const request = sent.filter(message => message.type === 'run_menu_item').at(-1)!
        expect(request).toMatchObject({type: 'run_menu_item', item_id: 'opaque-stop'})
        if (request.type !== 'run_menu_item') throw new Error('Expected action request')
        handlers.onMessage({type: 'action_started', v: PROTOCOL_VERSION, request_id: request.request_id, entry_id: 9})
        handlers.onMessage({type: 'action_questions', v: PROTOCOL_VERSION, questions: [{entry_id: 9, question_id: 1, can_answer: true, reason: null, show_now: true, prompt: {id: 1, kind: 'confirm', question: 'Stop this container?', options: [], default: true}}]})
        await flushPromises()
        expect(wrapper.get('[aria-label="Command question"]').text()).toContain('Stop this container?')
        await wrapper.get('[aria-label="Command question"] form').trigger('submit')
        expect(sent.at(-1)).toMatchObject({type: 'answer_question', entry_id: 9, question_id: 1, value: true})
    } finally {
        wrapper.unmount()
        dashboard.stop()
    }
})
