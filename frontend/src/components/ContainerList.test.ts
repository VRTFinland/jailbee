import {mount} from '@vue/test-utils'
import {afterEach, expect, it, vi} from 'vitest'
import {DASHBOARD, Dashboard} from '../dashboard'
import {PROTOCOL_VERSION, type ViewSettings} from '../protocol'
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

function table(finePointer = true) {
    vi.stubGlobal('matchMedia', () => ({matches: finePointer, addEventListener() {}, removeEventListener() {}}))
    const send = vi.fn()
    const dashboard = new Dashboard(handlers => ({
        start() {
            handlers.onConnectionChange?.(true)
            handlers.onMessage({type: 'hello', v: PROTOCOL_VERSION, device_name: 'test'})
            handlers.onMessage(settings)
        },
        stop() {}, send,
    }))
    dashboard.start()
    const wrapper = mount(ContainerList, {
        attachTo: document.body,
        props: {
            sortField: null, sortDesc: false, columns: settings.columns.map(name => ({name, header: name.toUpperCase()})),
            sortable: new Set(settings.columns), repos: [], folded: new Set(), context: new Set(),
            selectionEnabled: false, selecting: false, selected: [],
        },
        global: {provide: {[DASHBOARD]: dashboard}},
    })
    mounted.push(wrapper, {unmount: () => dashboard.stop()})
    return {wrapper, send}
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
    expect(send).toHaveBeenCalledWith(expect.objectContaining({type: 'set_view_settings', columns: ['name', 'cpu', 'state']}))
})
