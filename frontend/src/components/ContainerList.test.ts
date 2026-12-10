import {findByRole, getByRole, queryByRole} from '@testing-library/dom'
import userEvent from '@testing-library/user-event'
import {createMemoryHistory, createRouter} from 'vue-router'
import {mount} from '@vue/test-utils'
import {afterEach, expect, it, vi} from 'vitest'
import {DASHBOARD, Dashboard} from '../dashboard'
import {PROTOCOL_VERSION, type ActionMenuEntry, type ContainerRow, type RepoRow, type ViewSettings} from '../protocol'
import ContainerList from './ContainerList.vue'

const settings: ViewSettings = {
    type: 'view_settings', v: PROTOCOL_VERSION, columns: ['name', 'state', 'cpu'], sort_field: null, sort_desc: false,
    fields: ['name', 'state', 'cpu', 'mounts', 'network'].map(name => ({name, label: name.toUpperCase(), sortable: true, sort_desc_first: false})),
}
const mounted: {unmount(): void}[] = []
afterEach(() => {
    for (const wrapper of mounted.splice(0)) wrapper.unmount()
    vi.unstubAllGlobals()
})

const row: ContainerRow = {name: 'work-one', short_name: 'one', agent: null, state: 'Running', phase: null,
    cells: ['one', '', '', ''], depth: 0, orchestrator: false, child_count: 0, child: null}

function table(finePointer = true, repos: RepoRow[] = [], docked = false) {
    vi.stubGlobal('matchMedia', () => ({matches: finePointer, addEventListener() {}, removeEventListener() {}}))
    const send = vi.fn<(message: import('../protocol').ClientMessage) => boolean>(() => true)
    const router = createRouter({history: createMemoryHistory(), routes: [
        {path: '/', name: 'front', component: {template: '<div />'}},
        {path: '/containers/:name', name: 'container', component: {template: '<div />'}},
    ]})
    void router.push('/')
    const dashboard = new Dashboard(handlers => ({
        start() {
            handlers.onConnectionChange?.(true)
            handlers.onMessage({type: 'hello', v: PROTOCOL_VERSION, device_name: 'test', view_timeout_seconds: 70})
            handlers.onMessage(settings)
        },
        stop() {}, send,
    }))
    dashboard.start()
    if (repos.length) {
        const entries: ActionMenuEntry[] = [{label: 'Network', icon: 'network', items: [
            {id: 'server-strict', label: 'Make strict', section: '', danger: false, disabled: true, reason: 'Policy'},
            {id: 'server-loose', label: 'Make loose', section: '', danger: false},
            {id: 'server-egress', label: 'Egress…', section: '', danger: false, view: 'egress', target: row.name},
        ]}, {id: 'server-stop', label: 'Stop', danger: false, section: ''}]
        Object.assign(dashboard.state, {actionsDisabled: false, actionMenus: {[row.name]: entries}})
    }
    const wrapper = mount(ContainerList, {
        attachTo: document.body,
        props: {
            sortField: null, sortDesc: false, columns: (repos.length ? ['name', 'mounts', 'network', 'loose_until'] : settings.columns).map(name => ({name, header: name.toUpperCase()})),
            sortable: new Set(settings.columns), repos, docked, folded: new Set<string>(), context: new Set<string>(),
            selectionEnabled: false, selecting: false, selected: [],
        },
        global: {plugins: [router], provide: {[DASHBOARD]: dashboard}},
    })
    mounted.push(wrapper, {unmount: () => dashboard.stop()})
    return {wrapper, send, router}
}

it('reorders headers through shared view settings without moving the pinned name', async () => {
    const {wrapper, send} = table()
    const cpu = wrapper.get('th[aria-label="CPU"]')
    const state = wrapper.get('th[aria-label="STATE"]')
    const name = wrapper.get('th[aria-label="NAME"]')
    expect(cpu.attributes('draggable')).toBe('true')
    expect(name.attributes('draggable')).not.toBe('true')

    await cpu.trigger('dragstart')
    await name.trigger('dragover')
    await name.trigger('drop')
    expect(send.mock.calls.some(([message]) => message.type === 'set_view_settings')).toBe(false)

    await cpu.trigger('dragstart')
    await state.trigger('dragover')
    await state.trigger('drop')
    expect(send.mock.calls.filter(([message]) => message.type === 'set_view_settings')).toHaveLength(1)
    expect(send).toHaveBeenLastCalledWith(expect.objectContaining({type: 'set_view_settings', columns: ['name', 'cpu', 'state']}))
})

it('preserves pending additions when dropping a header after the pinned name', async () => {
    const {wrapper, send} = table()
    const user = userEvent.setup()
    await user.click(getByRole(wrapper.element, 'button', {name: 'NAME column menu'}))
    await user.click(getByRole(document.body, 'menuitem', {name: 'Add column right'}))
    await user.click(getByRole(document.body, 'menuitem', {name: 'MOUNTS'}))
    expect(send).toHaveBeenLastCalledWith(expect.objectContaining({type: 'set_view_settings', columns: ['name', 'mounts', 'state', 'cpu']}))
    const name = wrapper.get('th[aria-label="NAME"]')
    await wrapper.get('th[aria-label="CPU"]').trigger('dragstart')
    await name.trigger('dragover', {clientX: 1})
    await name.trigger('drop')
    expect(send).toHaveBeenLastCalledWith(expect.objectContaining({type: 'set_view_settings', columns: ['name', 'cpu', 'mounts', 'state']}))
})

it('offers the chooser but not draggable headers on touch', async () => {
    const {wrapper} = table(false)
    expect(wrapper.get('th[aria-label="CPU"]').attributes('draggable')).toBe('false')
    const user = userEvent.setup()
    await user.click(getByRole(wrapper.element, 'button', {name: 'CPU column menu'}))
    await user.click(getByRole(document.body, 'menuitem', {name: 'Columns…'}))
    expect(await findByRole(document.body, 'dialog', {name: 'Columns'})).toBeTruthy()
})

it('inserts a hidden column after its header and opens Columns from the same menu', async () => {
    const {wrapper, send} = table()
    const user = userEvent.setup()
    expect(queryByRole(wrapper.element, 'button', {name: 'Choose columns'})).toBeNull()
    const trigger = getByRole(wrapper.element, 'button', {name: 'STATE column menu'})
    await user.click(trigger)
    await user.click(getByRole(document.body, 'menuitem', {name: 'Add column right'}))
    expect(getByRole(document.body, 'menuitem', {name: 'MOUNTS'})).toBeTruthy()
    expect(queryByRole(document.body, 'menuitem', {name: 'STATE'})).toBeNull()
    await user.click(getByRole(document.body, 'menuitem', {name: 'MOUNTS'}))
    expect(send).toHaveBeenCalledWith(expect.objectContaining({type: 'set_view_settings', columns: ['name', 'state', 'mounts', 'cpu']}))

    await user.click(trigger)
    await user.click(getByRole(document.body, 'menuitem', {name: 'Columns…'}))
    expect(await findByRole(document.body, 'dialog', {name: 'Columns'})).toBeTruthy()
})


it.each([false, true])('opens blank cell editors without leaving the row (docked: %s)', async docked => {
    const {wrapper, send, router} = table(true, [{prefix: 'work', containers: [row]}], docked)
    await router.isReady()
    const user = userEvent.setup()
    await user.click(getByRole(wrapper.element, 'button', {name: 'Mounts for work-one'}))
    const mountDialog = await findByRole(document.body, 'dialog', {name: 'Mounts — work-one'})
    expect(send).toHaveBeenCalledWith(expect.objectContaining({type: 'get_action_view', view: 'mounts', name: 'work-one'}))
    await user.click(getByRole(mountDialog, 'button', {name: 'Close Mounts'}))
    for (const label of ['Network for work-one', 'Loose network for work-one']) {
        await user.click(getByRole(wrapper.element, 'button', {name: label}))
        const menu = await findByRole(document.body, 'menu', {name: label})
        expect(getByRole(menu, 'menuitem', {name: 'Make strict'}).getAttribute('aria-disabled')).toBe('true')
        expect(queryByRole(menu, 'menuitem', {name: 'Stop'})).toBeNull()
        await user.click(getByRole(menu, 'menuitem', {name: 'Egress…'}))
        const dialog = await findByRole(document.body, 'dialog', {name: 'Egress for work-one'})
        await user.click(getByRole(dialog, 'button', {name: 'Close egress'}))
    }
    expect(router.currentRoute.value.name).toBe('front')
    expect(wrapper.emitted('showDetails')).toBeUndefined()
    await user.click(getByRole(wrapper.element, 'link', {name: 'one'}))
    if (docked) expect(wrapper.emitted('showDetails')).toEqual([['work-one', undefined]])
    else await vi.waitFor(() => expect(router.currentRoute.value.params.name).toBe('work-one'))
})

it('keeps editor cells plain in selection mode without opening a dialog', async () => {
    const {wrapper} = table(true, [{prefix: 'work', containers: [row]}])
    await wrapper.setProps({selectionEnabled: true, selecting: true})
    expect(queryByRole(wrapper.element, 'button', {name: 'Mounts for work-one'})).toBeNull()
    expect(queryByRole(wrapper.element, 'button', {name: 'Network for work-one'})).toBeNull()
    await wrapper.get('tr[data-container="work-one"] td:nth-child(2)').trigger('click')
    expect(wrapper.emitted('select')).toEqual([['work-one', {shiftKey: false, ctrlKey: false}]])
})

it.each(['Mounts', 'Network'])('preserves modifier selection on the %s cell', async label => {
    const {wrapper} = table(true, [{prefix: 'work', containers: [row]}])
    await wrapper.setProps({selectionEnabled: true})
    await wrapper.get(`button[aria-label="${label} for work-one"]`).trigger('click', {ctrlKey: true})
    expect(wrapper.emitted('select')).toEqual([['work-one', {shiftKey: false, ctrlKey: true}]])
    expect(queryByRole(document.body, 'dialog')).toBeNull()
    expect(queryByRole(document.body, 'menu')).toBeNull()
})
