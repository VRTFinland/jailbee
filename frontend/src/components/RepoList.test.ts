import {config} from "@vue/test-utils"
config.global.stubs.DialogPortal = {template: "<slot />"}
import {enableAutoUnmount, flushPromises, mount} from "@vue/test-utils"
import {defineComponent} from "vue"
import ContainerFilter from "./ContainerFilter.vue"
import {getByRole, queryByRole} from "@testing-library/dom"
import userEvent from "@testing-library/user-event"
import {afterEach, beforeEach, describe, expect, it, vi} from "vitest"
import {reloadSettings, updateSettings} from "../settings"
import {createMemoryHistory} from "vue-router"
import {createAppRouter} from "../router"
import type {FrontPageView} from "../protocol"
import RepoList from "./RepoList.vue"
import ContainerActions from "./ContainerActions.vue"
import {DASHBOARD, Dashboard, type SocketLike} from "../dashboard"
import {PROTOCOL_VERSION} from "../protocol"
import type {SocketHandlers} from "../socket"
import ListCell from './ui/ListCell.vue'
import {CONTEXT_SAMPLES} from './ui/context-samples'

const view: FrontPageView = {
    seq: 1,
    gathered_at: "2026-11-21T12:00:00Z", stale: false, stale_reason: null,
    columns: [
        {name: "name", header: "NAME"},
        {name: "state", header: "ST"},
        {name: "agent_compact", header: "AI"},
        {name: "pr", header: "PR"},
    ],
    repos: [
        {
            prefix: "alpha",
            containers: [
                {name: "alpha-1", short_name: "1", agent: "waiting", state: "Running", phase: "booting", depth: 0, orchestrator: false, child_count: 0, child: null, cells: ["1", "▶", "◆ 5m", ""]},
                {name: "alpha-2", short_name: "2", agent: null, state: "Stopped", phase: null, depth: 0, orchestrator: false, child_count: 0, child: null, cells: ["2", "■", "—", "#7"]},
            ],
        },
        {prefix: "empty", containers: []},
    ],
}

function mountList() {
    return mount(defineComponent({
        components: {ContainerFilter, RepoList}, props: ["view", "listedContainers"],
        template: '<ContainerFilter /><RepoList :view="view" :listed-containers="listedContainers" />',
    }), {props: {view}, global: {plugins: [createAppRouter(createMemoryHistory())]}})
}

enableAutoUnmount(afterEach)
async function chooseFilter(wrapper: ReturnType<typeof mount>, name: string) {
    await wrapper.get('button[aria-label^="Container filter:"]').trigger('click')
    await flushPromises()
    getByRole(document.body, 'menuitem', {name}).click()
    await flushPromises()
}

describe("RepoList", () => {
    beforeEach(() => reloadSettings())

    it('offers explicit sorting and hiding from column menus', async () => {
        let handlers!: SocketHandlers
        const send = vi.fn((_message: import('../protocol').ClientMessage) => true)
        const dashboard = new Dashboard(h => { handlers = h; return {start() {}, stop() {}, send} })
        dashboard.start()
        handlers.onConnectionChange?.(true)
        handlers.onMessage({type: 'view_settings', v: PROTOCOL_VERSION, columns: ['name', 'state'], sort_field: null, sort_desc: false, display_modes: {cpu: 'bar'}, fields: [
            {name: 'name', label: 'NAME', sortable: true, sort_desc_first: false},
            {name: 'state', label: 'ST', sortable: false, sort_desc_first: false},
        ]})
        const wrapper = mount(RepoList, {attachTo: document.body, props: {layout: 'list', view}, global: {plugins: [createAppRouter(createMemoryHistory())], provide: {[DASHBOARD]: dashboard}}})
        await wrapper.get('button[aria-label="NAME column menu"]').trigger('click')
        await flushPromises()
        expect(queryByRole(document.body, 'menuitem', {name: 'Hide column'})).toBeNull()
        getByRole(document.body, 'menuitem', {name: 'Sort descending'}).click()
        expect(send).toHaveBeenLastCalledWith(expect.objectContaining({type: 'set_view_settings', columns: ['name', 'state'], sort_field: 'name', sort_desc: true, display_modes: {cpu: 'bar'}}))
        await flushPromises()
        await wrapper.get('button[aria-label="ST column menu"]').trigger('click')
        await flushPromises()
        expect(queryByRole(document.body, 'menuitem', {name: 'Sort ascending'})).toBeNull()
        getByRole(document.body, 'menuitem', {name: 'Hide column'}).click()
        expect(send).toHaveBeenLastCalledWith(expect.objectContaining({type: 'set_view_settings', columns: ['name'], sort_field: 'name', sort_desc: true, display_modes: {cpu: 'bar'}}))
        dashboard.stop()
    })

    it('opens the shared chooser from a header without invoking row shortcuts', async () => {
        const dashboard = new Dashboard(() => ({start() {}, stop() {}, send() {}}))
        dashboard.state.viewSettings = {type: 'view_settings', v: PROTOCOL_VERSION, columns: ['name', 'state'], sort_field: null, sort_desc: false, fields: [
            {name: 'name', label: 'NAME', sortable: true, sort_desc_first: false},
            {name: 'state', label: 'ST', sortable: false, sort_desc_first: false},
        ]}
        const wrapper = mount(RepoList, {attachTo: document.body, props: {layout: 'list', view, cursor: 'alpha-1'}, global: {plugins: [createAppRouter(createMemoryHistory())], provide: {[DASHBOARD]: dashboard}}})
        const trigger = wrapper.get('button[aria-label="ST column menu"]')
        await trigger.trigger('keydown', {key: 'Enter'})
        expect(wrapper.emitted('open')).toBeUndefined()
        await flushPromises()
        getByRole(document.body, 'menuitem', {name: 'Columns…'}).click()
        await flushPromises()
        expect(getByRole(document.body, 'dialog', {name: 'Columns'})).toBeTruthy()
    })

    it('combines pending resource choices, checks them on reopening, and renders acknowledged values', async () => {
        let handlers!: SocketHandlers
        const send = vi.fn((_message: import('../protocol').ClientMessage) => true)
        const dashboard = new Dashboard(h => { handlers = h; return {start() {}, stop() {}, send} })
        dashboard.start()
        handlers.onConnectionChange?.(true)
        const columns = ['name', 'cpu', 'mem_pct', 'context']
        const wire = {type: 'view_settings' as const, v: PROTOCOL_VERSION, columns, sort_desc: false, sort_field: null,
            fields: columns.map(name => ({name, label: name.toUpperCase(), sortable: true, sort_desc_first: false, resource_display: name !== 'name'}))}
        handlers.onMessage(wire)
        const row = {...view.repos[0].containers[0], cells: ['1', '120%', '25%', '71% Warn'], card: {
            sessions: [], cpu: {percent: 120, limit_cores: 2, load_level: 'ok' as const},
            memory: {used_bytes: 256, limit_bytes: 1024, load_level: 'ok' as const}, git: {ahead: null, behind: null},
            context: CONTEXT_SAMPLES.warning,
        }}
        const wrapper = mount(RepoList, {attachTo: document.body, props: {layout: 'list', view: {...view,
            columns: wire.fields.map(({name, label}) => ({name, header: label})), repos: [{prefix: 'alpha', containers: [row]}],
        }}, global: {plugins: [createAppRouter(createMemoryHistory())], provide: {[DASHBOARD]: dashboard}}})
        const [, cpu, memory, context] = wrapper.get('tr[data-container]').findAll('td')
        expect(cpu.text()).toBe('120%')
        expect(cpu.find('[data-resource-bar]').exists()).toBe(true)
        await wrapper.get('button[aria-label="CPU column menu"]').trigger('click')
        await flushPromises()
        expect(getByRole(document.body, 'menuitemradio', {name: 'Both', checked: true})).toBeTruthy()
        getByRole(document.body, 'menuitemradio', {name: 'Number', checked: false}).click()
        expect(send).toHaveBeenLastCalledWith(expect.objectContaining({type: 'set_view_settings', columns, display_modes: {cpu: 'number'}}))
        await flushPromises()
        await wrapper.get('button[aria-label="CPU column menu"]').trigger('click')
        await flushPromises()
        expect(getByRole(document.body, 'menuitemradio', {name: 'Number', checked: true})).toBeTruthy()
        await userEvent.setup().keyboard('{Escape}')
        await flushPromises()
        await wrapper.get('button[aria-label="MEM_PCT column menu"]').trigger('click')
        await flushPromises()
        getByRole(document.body, 'menuitemradio', {name: 'Bar', checked: false}).click()
        const request = send.mock.lastCall?.[0]
        if (request?.type !== 'set_view_settings') throw new Error('Expected a view settings write')
        expect(request).toMatchObject({columns, display_modes: {cpu: 'number', mem_pct: 'bar'}})
        const acknowledged = {...wire, request_id: request.request_id, display_modes: {cpu: 'number', mem_pct: 'bar', context: 'bar'} as const}
        handlers.onMessage(acknowledged)
        await wrapper.vm.$nextTick()
        expect(cpu.text()).toBe('120%')
        expect(cpu.find('[data-resource-bar]').exists()).toBe(false)
        expect(memory.text()).toBe('')
        expect(memory.get('[data-resource-bar] > span').attributes('style')).toContain('width: 25%')
        expect(memory.get('[aria-label]').attributes('aria-label')).toBe('25%')
        expect(context.text()).toBe('Warn')
        expect(context.get('[aria-label]').attributes('aria-label')).toContain('71 percent')
        expect(context.find('[data-resource-bar]').exists()).toBe(true)
        await wrapper.setProps({view: {...wrapper.props('view'), repos: [{prefix: 'alpha', containers: [{...row, cells: ['1', '120%', '25%', '160k Warn'], card: {...row.card, context: CONTEXT_SAMPLES.warningNoWindow}}]}]}})
        expect(context.text()).toBe('160k Warn')
        expect(context.find('[data-resource-bar]').exists()).toBe(false)
        dashboard.stop()
    })

    it('keeps every enabled column at narrow widths', async () => {
        const original = globalThis.ResizeObserver
        globalThis.ResizeObserver = class {
            constructor(private callback: ResizeObserverCallback) {}
            observe(target: Element) { this.callback([{target, contentRect: {width: 200}} as ResizeObserverEntry], this) }
            unobserve() {}
            disconnect() {}
        }
        try {
            const wrapper = mount(RepoList, {props: {layout: 'list', view}, global: {plugins: [createAppRouter(createMemoryHistory())]}})
            await flushPromises()
            expect(wrapper.findAll('thead th').map(th => th.attributes('aria-label') ?? th.text().trim())).toEqual(['NAME', 'ST', 'AI', 'PR', 'Actions'])
        } finally {
            globalThis.ResizeObserver = original
        }
    })

    it.each([['normal', '62%', '62%'], ['warning', '71% Warn', '71%'], ['optimize', '30% Optimize', '30%'], ['pressure', '90% Pressure', '90%'], ['optimizeNoWindow', '320k Optimize', null]] as const)(
        'shows the server reading and urgency (%s)', (sample, text, width) => {
            const context = CONTEXT_SAMPLES[sample]
            const row = {...view.repos[0].containers[0], cells: ['1', text], card: {
                sessions: [], cpu: {percent: null, limit_cores: null, load_level: 'ok' as const},
                memory: {used_bytes: null, limit_bytes: null, load_level: 'ok' as const},
                git: {ahead: null, behind: null},
                context,
            }}
            const wrapper = mount(RepoList, {props: {layout: 'list', view: {...view,
                columns: [view.columns[0], {name: 'context', header: 'CONTEXT'}],
                repos: [{prefix: 'alpha', containers: [row]}],
            }}, global: {plugins: [createAppRouter(createMemoryHistory())]}})
            const cell = wrapper.get('tr[data-container="alpha-1"]').findAll('td')[1]
            // The server's text already names the urgency: it is not repeated.
            expect(cell.text()).toBe(text)
            expect(cell.get('[aria-label]').attributes('aria-label')).toContain(context.context_reason ?? 'Normal')
            if (width) expect(cell.get(`.ui-load-track[data-level="${context.context_urgency}"]`).get('span').attributes('style')).toContain(`width: ${width}`)
            else expect(cell.find('.ui-load-track').exists()).toBe(false)
        },
    )

    it('keeps the urgency word beside a bar without a number', () => {
        const row = {...view.repos[0].containers[0], card: {
            sessions: [], cpu: {percent: null, limit_cores: null, load_level: 'ok' as const},
            memory: {used_bytes: null, limit_bytes: null, load_level: 'ok' as const}, git: {ahead: null, behind: null},
            context: CONTEXT_SAMPLES.optimize,
        }}
        const cell = mount(ListCell, {props: {column: 'context', text: '30% Optimize', row, displayMode: 'bar'}})
        expect(cell.find('.ui-load-track').exists()).toBe(true)
        expect(cell.text()).toBe('Optimize')
    })

    it('opens the server lifecycle actions from a state cell without moving the cursor', async () => {
        const dashboard = new Dashboard(() => ({start() {}, stop() {}, send() {}}))
        dashboard.state.actionsDisabled = false
        dashboard.state.actionMenus['alpha-2'] = [{label: 'Lifecycle', icon: 'lifecycle', items: [{id: 'start', label: 'Start', icon: 'start', section: '', danger: false}]}]
        const wrapper = mount(RepoList, {attachTo: document.body, props: {layout: 'list', view}, global: {plugins: [createAppRouter(createMemoryHistory())], provide: {[DASHBOARD]: dashboard}}})
        await wrapper.get('tr[data-container="alpha-2"] [data-status-menu]').trigger('click')
        await flushPromises()
        expect(getByRole(document.body, 'menuitem', {name: 'Start'})).toBeTruthy()
        expect(wrapper.emitted('cursor')).toBeUndefined()
    })

    it('offers only the running container lifecycle leaves and suppresses row double-click', async () => {
        const dashboard = new Dashboard(() => ({start() {}, stop() {}, send() {}}))
        dashboard.state.actionsDisabled = false
        const leaf = (label: string, icon: string) => ({id: icon, label, icon, section: '', danger: false})
        dashboard.state.actionMenus['alpha-1'] = [{label: 'Lifecycle', icon: 'lifecycle', items: [leaf('Restart', 'restart'), leaf('Stop', 'stop'), leaf('Destroy', 'destroy')]}, leaf('Outbox', 'outbox')]
        const wrapper = mount(RepoList, {attachTo: document.body, props: {layout: 'list', view}, global: {plugins: [createAppRouter(createMemoryHistory())], provide: {[DASHBOARD]: dashboard}}})
        const trigger = wrapper.get('tr[data-container="alpha-1"] [data-status-menu]')
        await trigger.trigger('click')
        await trigger.trigger('dblclick')
        await flushPromises()
        expect([...document.body.querySelectorAll('[role="menuitem"]')].map(el => el.textContent?.trim())).toEqual(['Restart', 'Stop', 'Destroy'])
        expect(wrapper.emitted('open')).toBeUndefined()
    })

    it('keeps state plain when commands are disabled even with cached lifecycle actions', () => {
        const dashboard = new Dashboard(() => ({start() {}, stop() {}, send() {}}))
        dashboard.state.actionsDisabled = true
        dashboard.state.actionMenus['alpha-2'] = [{id: 'start', label: 'Start', icon: 'start', section: '', danger: false}]
        const wrapper = mount(RepoList, {props: {layout: 'list', view}, global: {plugins: [createAppRouter(createMemoryHistory())], provide: {[DASHBOARD]: dashboard}}})
        const state = wrapper.get<HTMLElement>('tr[data-container="alpha-2"] td:nth-child(2)')
        expect(state.find('button').exists()).toBe(false)
        expect(state.text()).toBe('')
        expect(getByRole(state.element, 'img', {name: 'stopped'}).title).toBe('stopped')
    })

    it.each(['running', 'booting', 'stopped'])('represents %s by an icon and a tooltip', label => {
        const row = {...view.repos[0].containers[0], state: label === 'stopped' ? 'Stopped' : 'Running', phase: label === 'booting' ? 'booting' : null}
        const wrapper = mount(RepoList, {props: {layout: 'list', view: {...view, repos: [{prefix: 'alpha', containers: [row]}]}},
            global: {plugins: [createAppRouter(createMemoryHistory())]}})
        const cell = wrapper.get<HTMLElement>('tr[data-container] td:nth-child(2)')
        expect(cell.text()).toBe('')
        expect(getByRole(cell.element, 'img', {name: label}).title).toBe(label)
        expect(cell.find('svg').exists()).toBe(true)
    })

    it('puts create and pending action details on the state spinner instead of the name', () => {
        const dashboard = new Dashboard(() => ({start() {}, stop() {}, send() {}}))
        dashboard.state.pendingActions.push({requestId: 'restart', target: 'alpha-2', label: 'Restarting container'})
        const [first, second] = view.repos[0].containers
        const creating = {...first, create_phase: 'cloning repository'}
        const wrapper = mount(RepoList, {props: {layout: 'list', view: {...view, repos: [{prefix: 'alpha', containers: [creating, second]}]}},
            global: {plugins: [createAppRouter(createMemoryHistory())], provide: {[DASHBOARD]: dashboard}}})
        for (const [name, text] of [[first.name, 'Creating · cloning repository'], [second.name, 'Restarting container']]) {
            const [identity, state] = wrapper.get(`tr[data-container="${name}"]`).findAll('td')
            expect(identity.text()).not.toContain(text)
            expect(state.text()).toBe('')
            expect(getByRole(state.element, 'img', {name: text}).title).toBe(text)
        }
    })

    it('names an icon-only merge conflict link with the full conflict text', () => {
        const text = 'Conflicts with dev: 2 files'
        const row = {...view.repos[0].containers[0], cells: ['1', text]}
        const wrapper = mount(RepoList, {props: {layout: 'list', view: {...view,
            columns: [view.columns[0], {name: 'conflict', header: 'MERGE'}], repos: [{prefix: 'alpha', containers: [row]}],
        }}, global: {plugins: [createAppRouter(createMemoryHistory())]}})
        const cell = wrapper.get<HTMLElement>('tr[data-container] td:nth-child(2)')
        expect(cell.text()).toBe('')
        const link = getByRole(cell.element, 'link', {name: text})
        expect(link.title).toBe(text)
        expect(link.getAttribute('href')).toBe('/containers/alpha-1?section=git')
        expect(link.querySelector('svg')).not.toBeNull()
    })

    it('opens outbox and orchestration from populated cells and keeps empty outbox as cursor movement', async () => {
        let handlers!: SocketHandlers
        const send = vi.fn()
        const dashboard = new Dashboard(h => { handlers = h; return {start() {}, stop() {}, send} })
        dashboard.start()
        handlers.onConnectionChange?.(true)
        handlers.onMessage({type: 'hello', v: PROTOCOL_VERSION, device_name: 'test', view_timeout_seconds: 70})
        const rows = view.repos[0].containers.map((row, i) => ({...row, orchestrator: i === 0, child_count: i === 0 ? 2 : 0, cells: [row.short_name, i === 0 ? '3' : '', i === 0 ? '2' : '']}))
        const snapshot = {...view, columns: [view.columns[0], {name: 'outbox', header: 'OUTBOX'}, {name: 'children', header: 'CHILDREN'}], repos: [{prefix: 'alpha', containers: rows}]}
        const wrapper = mount(RepoList, {attachTo: document.body, props: {layout: 'list', view: snapshot}, global: {plugins: [createAppRouter(createMemoryHistory())], provide: {[DASHBOARD]: dashboard}}})
        await wrapper.get<HTMLElement>('tr[data-container="alpha-2"] td:nth-child(2)').trigger('click')
        expect(wrapper.emitted('cursor')?.[0]).toEqual(['alpha-2'])
        await wrapper.get('tr[data-container="alpha-1"] td:nth-child(2) button').trigger('click')
        await flushPromises()
        expect(getByRole(document.body, 'dialog', {name: 'Outbox'})).toBeTruthy()
        expect(send).toHaveBeenCalledWith(expect.objectContaining({type: 'get_action_view', view: 'outbox', name: 'alpha-1', intent: 'refresh'}))
        expect(wrapper.emitted('cursor')).toHaveLength(1)
        wrapper.unmount()
        const second = mount(RepoList, {attachTo: document.body, props: {layout: 'list', view: snapshot}, global: {plugins: [createAppRouter(createMemoryHistory())], provide: {[DASHBOARD]: dashboard}}})
        getByRole(second.element, 'button', {name: /Orchestration for 1.*0 active.*2 total/}).click()
        await second.vm.$nextTick()
        await flushPromises()
        expect(getByRole(document.body, 'dialog', {name: /Orchestration for/})).toBeTruthy()
        expect(second.emitted('cursor')).toBeUndefined()
        second.unmount()
        dashboard.stop()
    })

    it.each(['agent', 'agent_compact'])('links each %s session without moving the cursor', async column => {
        const row = {...view.repos[0].containers[0], cells: ['1', ''], card: {
            sessions: [{agent: 'codex', session_id: 'two', state: 'idle', activity_age_seconds: 120}, {agent: 'claude', session_id: 'one', state: 'waiting', activity_age_seconds: 5}],
            cpu: {percent: null, limit_cores: null, load_level: 'ok' as const}, memory: {used_bytes: null, limit_bytes: null, load_level: 'ok' as const}, git: {ahead: null, behind: null},
        }}
        const wrapper = mount(RepoList, {props: {layout: 'list', view: {...view, columns: [view.columns[0], {name: column, header: 'AI'}], repos: [{prefix: 'alpha', containers: [row]}]}}, global: {plugins: [createAppRouter(createMemoryHistory())]}})
        const links = wrapper.get('tr[data-container="alpha-1"]').findAll('td')[1].findAll('a')
        expect(links).toHaveLength(2)
        expect(links[0].attributes('href')).toContain('/claude/one')
        expect(links[1].attributes('href')).toContain('/codex/two')
        expect(links[0].attributes('aria-label')).toContain('claude')
        await links[0].trigger('click')
        expect(wrapper.emitted('cursor')).toBeUndefined()
    })

    it.each(['agent', 'agent_compact'])('links an empty %s cell to the container', async column => {
        const wrapper = mount(RepoList, {props: {layout: 'list', view: {...view, columns: [view.columns[0], {name: column, header: 'AI'}], repos: [{prefix: 'alpha', containers: [view.repos[0].containers[1]]}]}}, global: {plugins: [createAppRouter(createMemoryHistory())]}})
        const link = wrapper.get('tr[data-container="alpha-2"]').findAll('td')[1].get('a')
        expect(link.attributes('href')).toBe('/containers/alpha-2')
        await link.trigger('click')
        expect(wrapper.emitted('cursor')).toBeUndefined()
    })

    it('shows every card warning beside the table name only when warnings exist', async () => {
        const info = view.repos[0].containers[0]
        const base = {sessions: [], cpu: {percent: null, limit_cores: null, load_level: 'ok' as const},
            memory: {used_bytes: null, limit_bytes: null, load_level: 'ok' as const}, git: {ahead: null, behind: null}}
        const snapshot = (warnings: NonNullable<NonNullable<typeof info.card>['warnings']>, conflicts_known = true) => ({...view,
            repos: [{prefix: 'alpha', containers: [{...info, card: {...base, warnings, conflicts_known}}]}],
        })
        const wrapper = mount(RepoList, {props: {layout: 'list', view: snapshot([])},
            global: {plugins: [createAppRouter(createMemoryHistory())]}})
        const name = () => wrapper.get('tr[data-container="alpha-1"]').findAll('td')[0]
        expect(queryByRole(name().element, 'img')).toBeNull()
        await wrapper.setProps({view: snapshot([
            {kind: 'conflict', label: 'Merge conflict'}, {kind: 'failed_job', label: 'Creation failed'},
        ])})
        const warning = getByRole(name().element, 'img', {name: /Merge conflict.*Creation failed/})
        expect(warning.getAttribute('title')).toBe('Merge conflict · Creation failed')
        expect(name().get('a').element.nextElementSibling).toBe(warning.closest('[title]'))
        expect(warning.hasAttribute('data-unknown')).toBe(false)
        await wrapper.setProps({view: snapshot([], false)})
        expect(getByRole(name().element, 'img', {name: 'Merge conflicts unknown'}).hasAttribute('data-unknown')).toBe(true)
        await wrapper.setProps({view: snapshot([{kind: 'failed_job', label: 'Creation failed'}], false)})
        expect(getByRole(name().element, 'img', {name: 'Creation failed · Merge conflicts unknown'}).hasAttribute('data-unknown')).toBe(false)
    })

    it.each(['list', 'cards'] as const)('shows a closable full card only in the table context menu (%s)', async layout => {
        const dashboard = new Dashboard(() => ({start() {}, stop() {}, send: vi.fn()}))
        dashboard.state.actionMenus['alpha-1'] = [{id: 'start', label: 'Start', section: '', danger: false}]
        const wrapper = mount(RepoList, {attachTo: document.body, props: {layout, view},
            global: {plugins: [createAppRouter(createMemoryHistory())], provide: {[DASHBOARD]: dashboard}}})
        await wrapper.get('[data-container="alpha-1"]').trigger('contextmenu', {button: 2, clientX: 120, clientY: 160})
        await flushPromises()
        const menu = getByRole(document.body, 'menu', {name: 'Actions for alpha-1'})
        const card = menu.querySelector('.ui-menu-summary-card[data-container="alpha-1"]')
        if (layout === 'cards') { expect(card).toBeNull(); return }
        expect(card).not.toBeNull()
        expect(card!.compareDocumentPosition(getByRole(menu, 'menuitem', {name: 'Start'})) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy()
        ;(card!.querySelector('a.list-row-link') as HTMLAnchorElement).click()
        await flushPromises()
        expect(queryByRole(document.body, 'menu', {name: 'Actions for alpha-1'})).toBeNull()
        await wrapper.get('tr[data-container="alpha-1"] button[aria-label="Actions for alpha-1"]').trigger('keydown', {key: 'Enter'})
        await flushPromises()
        expect(getByRole(document.body, 'menu', {name: 'Actions for alpha-1'}).querySelector('.ui-menu-summary-card[data-container="alpha-1"]')).toBeTruthy()
    })

    it('links each populated section cell and leaves plain cells to the cursor', async () => {
        const info = view.repos[0].containers[0]
        const columns = ['name', 'sync', 'wt', 'conflict', 'ahead_count', 'behind_count', 'host_ahead',
            'host_behind', 'network', 'loose_until', 'mounts', 'inbox', 'created']
        const row = {...info, cells: ['1', '↑0 ↓1', 'clean', 'conflict', '0', '1', '2', '3', '2h', 'later', 'AWS', '2', '1d'], card: {
            sessions: [], cpu: {percent: null, limit_cores: null, load_level: 'ok' as const},
            memory: {used_bytes: null, limit_bytes: null, load_level: 'ok' as const},
            git: {ahead: 0, behind: 1, target: 'host' as const}, inbox_unread: 2,
            exceptions: {loose: true, loose_seconds_left: 7200, egress: ['example.net'],
                mounts: [{kind: 'aws', letter: 'A', configured: true, attached: true, seconds_left: 120, level: 'short' as const}]},
        }}
        const wrapper = mount(RepoList, {props: {layout: 'list', view: {...view,
            columns: columns.map(name => ({name, header: name})), repos: [{prefix: 'alpha', containers: [row]}],
        }}, global: {plugins: [createAppRouter(createMemoryHistory())]}})
        const cells = wrapper.get('tr[data-container="alpha-1"]').findAll('td')
        const hrefs = cells.slice(1, columns.indexOf('created')).map(cell => cell.findAll('a').map(link => link.attributes('href')))
        expect(hrefs).toEqual([
            ...Array.from({length: 7}, () => ['/containers/alpha-1?section=git']),
            ['/containers/alpha-1?section=exceptions', '/containers/alpha-1?section=exceptions'],
            ['/containers/alpha-1?section=exceptions'], ['/containers/alpha-1?section=mounts'],
            ['/containers/alpha-1?section=attention'],
        ])
        expect(cells[4].get('a').text()).toBe('↑0')
        expect(cells[8].get('[data-exception="loose"]').text()).toBe('2h')
        expect(cells[8].get('[data-exception="egress"]').text()).toBe('+1')
        expect(cells[10].get('[data-level="short"]').text()).toBe('A')
        await cells[12].trigger('click')
        expect(wrapper.emitted('cursor')).toEqual([['alpha-1']])
    })

    it('leaves detached mounts and unrecognized network modes visible but inert', async () => {
        const row = {...view.repos[0].containers[0], cells: ['1', 'A', 'isolated', ''], card: {
            sessions: [], cpu: {percent: null, limit_cores: null, load_level: 'ok' as const},
            memory: {used_bytes: null, limit_bytes: null, load_level: 'ok' as const}, git: {ahead: null, behind: null},
            exceptions: {loose: false, loose_seconds_left: null, egress: [],
                mounts: [{kind: 'aws', letter: 'A', configured: true, attached: false, seconds_left: null, level: 'off' as const}]},
        }}
        const wrapper = mount(RepoList, {props: {layout: 'list', view: {...view,
            columns: ['name', 'mounts', 'network', 'loose_until'].map(name => ({name, header: name})),
            repos: [{prefix: 'alpha', containers: [row]}],
        }}, global: {plugins: [createAppRouter(createMemoryHistory())]}})
        const cells = wrapper.get('tr[data-container="alpha-1"]').findAll('td')
        expect(cells[1].get('[data-level="off"]').text()).toBe('A')
        expect(cells[1].find('a').exists()).toBe(false)
        expect(cells[2].text()).toBe('isolated')
        expect(cells[2].find('a').exists()).toBe(false)
        expect(cells[3].find('a').exists()).toBe(false)
        await cells[1].trigger('click')
        expect(wrapper.emitted('cursor')).toEqual([['alpha-1']])
    })

    it('selects on a touch long-press on a section link without navigating or opening the menu', async () => {
        vi.useFakeTimers()
        const dashboard = new Dashboard(() => ({start() {}, stop() {}, send: vi.fn()}))
        dashboard.state.actionsDisabled = false
        dashboard.state.actionMenus['alpha-1'] = [{id: 'start', label: 'Start', section: '', danger: false}]
        const router = createAppRouter(createMemoryHistory())
        await router.push('/')
        const before = router.currentRoute.value.fullPath
        const row = {...view.repos[0].containers[0], cells: ['1', '+12 -3']}
        const wrapper = mount(RepoList, {attachTo: document.body, props: {layout: 'list', view: {...view,
            columns: [view.columns[0], {name: 'wt', header: 'WT'}], repos: [{prefix: 'alpha', containers: [row]}],
        }}, global: {plugins: [router], provide: {[DASHBOARD]: dashboard}}})
        try {
            const link = wrapper.get('tr[data-container="alpha-1"] a[href$="section=git"]')
            await link.trigger('pointerdown', {pointerType: 'touch', button: 0})
            const context = new MouseEvent('contextmenu', {bubbles: true, cancelable: true})
            link.element.dispatchEvent(context)
            expect(context.defaultPrevented).toBe(true)
            expect(queryByRole(document.body, 'menu')).toBeNull()
            await vi.advanceTimersByTimeAsync(560)
            await link.trigger('pointerup', {pointerType: 'touch', button: 0})
            await link.trigger('click')
            await flushPromises()
            expect(wrapper.get('tr[data-container="alpha-1"]').classes()).toContain('selected')
            expect(router.currentRoute.value.fullPath).toBe(before)
            expect(queryByRole(document.body, 'menu')).toBeNull()
        } finally { wrapper.unmount(); vi.useRealTimers() }
    })

    it("keeps shared actions on unchanged pushes and refetches selected state changes", async () => {
        updateSettings({containerFilter: 'all'})
        let handlers!: SocketHandlers
        const send = vi.fn()
        const dashboard = new Dashboard((h): SocketLike => { handlers = h; return {start() {}, stop() {}, send} })
        dashboard.start()
        handlers.onMessage({type: 'action_menus', v: PROTOCOL_VERSION, disabled: false})
        const wrapper = mount(RepoList, {props: {view}, global: {plugins: [createAppRouter(createMemoryHistory())], provide: {[DASHBOARD]: dashboard}}})
        await wrapper.get('[data-container="alpha-1"]').trigger('click', {ctrlKey: true})
        const requests = () => send.mock.calls.map(call => call[0]).filter(m => m.type === 'get_bulk_actions')
        const first = requests().at(-1)
        expect(wrapper.get('[role="toolbar"]').text()).not.toContain('No shared actions')
        handlers.onMessage({type: 'bulk_actions', v: PROTOCOL_VERSION, request_id: first.request_id, actions: [{verb: 'restart', label: 'Restart'}]})
        await wrapper.vm.$nextTick()
        expect(wrapper.get('[role="toolbar"]').text()).toContain('Restart')
        await wrapper.setProps({view: {...view, seq: 2}})
        expect(requests()).toHaveLength(1)
        expect(wrapper.get('[role="toolbar"]').text()).toContain('Restart')
        const [row, other] = view.repos[0].containers
        await wrapper.setProps({view: {...view, seq: 3, repos: [{prefix: 'alpha', containers: [{...row, state: 'Stopped'}, other]}]}})
        expect(requests()).toHaveLength(2)
        expect(wrapper.get('[role="toolbar"]').text()).toContain('Restart')
        expect(wrapper.get('[role="toolbar"]').text()).not.toContain('No shared actions')
    })

    it.each([true, false])("retries shared actions after reconnect (initial send accepted: %s)", async accepted => {
        updateSettings({containerFilter: 'all'})
        let handlers!: SocketHandlers
        const send = vi.fn((_message: import('../protocol').ClientMessage) => accepted)
        const dashboard = new Dashboard((h): SocketLike => { handlers = h; return {start() {}, stop() {}, send} })
        dashboard.start()
        handlers.onMessage({type: 'action_menus', v: PROTOCOL_VERSION, disabled: false})
        const wrapper = mount(RepoList, {props: {view}, global: {plugins: [createAppRouter(createMemoryHistory())], provide: {[DASHBOARD]: dashboard}}})
        await wrapper.get('[data-container="alpha-1"]').trigger('click', {ctrlKey: true})
        const requests = () => send.mock.calls.map(call => call[0]).filter(m => m.type === 'get_bulk_actions')
        expect(requests()).toHaveLength(1)
        handlers.onConnectionChange?.(false)
        send.mockReturnValue(true)
        handlers.onConnectionChange?.(true)
        await wrapper.setProps({view: {...view, seq: 2}})
        expect(requests()).toHaveLength(2)
        expect(requests()[1].targets).toEqual(['alpha-1'])
        handlers.onMessage({type: 'bulk_actions', v: PROTOCOL_VERSION, request_id: requests()[0].request_id, actions: []})
        expect(dashboard.state.bulkActionsPending).toBe(true)
        handlers.onMessage({type: 'bulk_actions', v: PROTOCOL_VERSION, request_id: requests()[1].request_id, actions: [{verb: 'restart', label: 'Restart'}]})
        await wrapper.vm.$nextTick()
        expect(wrapper.get('[role="toolbar"]').text()).toContain('Restart')
        expect(dashboard.state.bulkActionsPending).toBe(false)
        await wrapper.get('[aria-label="Close selection"]').trigger('click')
        const count = requests().length
        handlers.onConnectionChange?.(false)
        handlers.onConnectionChange?.(true)
        expect(requests()).toHaveLength(count)
    })

    it("does not recover a selection after its list has unmounted", async () => {
        updateSettings({containerFilter: 'all'})
        let handlers!: SocketHandlers
        const send = vi.fn()
        const dashboard = new Dashboard((h): SocketLike => { handlers = h; return {start() {}, stop() {}, send} })
        dashboard.start()
        handlers.onMessage({type: 'action_menus', v: PROTOCOL_VERSION, disabled: false})
        const wrapper = mount(RepoList, {props: {view}, global: {plugins: [createAppRouter(createMemoryHistory())], provide: {[DASHBOARD]: dashboard}}})
        await wrapper.get('[data-container="alpha-1"]').trigger('click', {ctrlKey: true})
        wrapper.unmount()
        const count = send.mock.calls.filter(call => call[0].type === 'get_bulk_actions').length
        handlers.onConnectionChange?.(false)
        handlers.onConnectionChange?.(true)
        expect(send.mock.calls.filter(call => call[0].type === 'get_bulk_actions')).toHaveLength(count)
    })

    it("backs out of More with Escape without clearing the selection", async () => {
        updateSettings({containerFilter: 'all'})
        let handlers!: SocketHandlers
        const send = vi.fn()
        const dashboard = new Dashboard((h): SocketLike => { handlers = h; return {start() {}, stop() {}, send} })
        dashboard.start()
        handlers.onMessage({type: 'action_menus', v: PROTOCOL_VERSION, disabled: false})
        const wrapper = mount(RepoList, {attachTo: document.body, props: {view}, global: {plugins: [createAppRouter(createMemoryHistory())], provide: {[DASHBOARD]: dashboard}}})
        await wrapper.get('[data-container="alpha-1"]').trigger('click', {ctrlKey: true})
        const request = send.mock.calls.map(call => call[0]).find(message => message.type === 'get_bulk_actions')
        handlers.onMessage({type: 'bulk_actions', v: PROTOCOL_VERSION, request_id: request.request_id, actions: [{verb: 'restart', label: 'Restart'}, {verb: 'stop', label: 'Stop'}, {verb: 'destroy', label: 'Destroy', danger: true}]})
        await flushPromises()
        const user = userEvent.setup()
        getByRole(document.body, 'button', {name: 'More'}).focus()
        await user.keyboard('{Enter}')
        expect(getByRole(document.body, 'menu')).toBeTruthy()
        await user.keyboard('{Escape}')
        await flushPromises()
        expect(queryByRole(document.body, 'menu')).toBeNull()
        expect(getByRole(document.body, 'toolbar', {name: 'Selected containers'})).toBeTruthy()
        await user.keyboard('{Escape}')
        await flushPromises()
        expect(queryByRole(document.body, 'toolbar', {name: 'Selected containers'})).toBeNull()
    })

    it("refetches shared actions when only the server action fingerprint changes", async () => {
        updateSettings({containerFilter: 'all'})
        let handlers!: SocketHandlers
        const send = vi.fn()
        const dashboard = new Dashboard((h): SocketLike => { handlers = h; return {start() {}, stop() {}, send} })
        dashboard.start()
        handlers.onMessage({type: 'action_menus', v: PROTOCOL_VERSION, disabled: false})
        const wrapper = mount(RepoList, {props: {view}, global: {plugins: [createAppRouter(createMemoryHistory())], provide: {[DASHBOARD]: dashboard}}})
        await wrapper.get('[data-container="alpha-1"]').trigger('click', {ctrlKey: true})
        const requests = () => send.mock.calls.map(call => call[0]).filter(m => m.type === 'get_bulk_actions')
        expect(requests()).toHaveLength(1)
        const [row, other] = view.repos[0].containers
        const changed = {...view, repos: [{prefix: 'alpha', containers: [{...row, actions_key: 'changed-policy'}, other]}]}
        await wrapper.setProps({view: changed})
        expect(requests()).toHaveLength(2)
        await wrapper.setProps({view: {...changed, seq: 3}})
        expect(requests()).toHaveLength(2)
    })

    it("refetches shared actions when a temporarily missing target returns", async () => {
        updateSettings({containerFilter: 'all'})
        let handlers!: SocketHandlers
        const send = vi.fn()
        const dashboard = new Dashboard((h): SocketLike => { handlers = h; return {start() {}, stop() {}, send} })
        dashboard.start()
        handlers.onMessage({type: 'action_menus', v: PROTOCOL_VERSION, disabled: false})
        const wrapper = mount(RepoList, {props: {view}, global: {plugins: [createAppRouter(createMemoryHistory())], provide: {[DASHBOARD]: dashboard}}})
        await wrapper.get('[data-container="alpha-1"]').trigger('click', {ctrlKey: true})
        const requests = () => send.mock.calls.map(call => call[0]).filter(m => m.type === 'get_bulk_actions')
        handlers.onMessage({type: 'bulk_actions', v: PROTOCOL_VERSION, request_id: requests().at(-1).request_id, actions: [{verb: 'restart', label: 'Restart'}]})
        const [row, other] = view.repos[0].containers
        await wrapper.setProps({view: {...view, seq: 2, repos: [{prefix: 'alpha', containers: [{...row, state: 'Stopped'}, other]}]}})
        const pending = requests().at(-1)
        await wrapper.setProps({view: {...view, seq: 3, repos: [{prefix: 'alpha', containers: [other]}]}})
        handlers.onMessage({type: 'bulk_actions', v: PROTOCOL_VERSION, request_id: pending.request_id, actions: [{verb: 'restart', label: 'Restart'}]})
        await wrapper.vm.$nextTick()
        expect(wrapper.get('[role="toolbar"]').text()).toContain('1 selected')
        expect(wrapper.get('[role="toolbar"]').text()).toContain('Restart')
        await wrapper.setProps({view: {...view, seq: 4, repos: [{prefix: 'alpha', containers: [{...row, state: 'Stopped'}, other]}]}})
        expect(requests()).toHaveLength(3)
    })

    it("accepts a settled empty result for the same selection", async () => {
        updateSettings({containerFilter: 'all'})
        let handlers!: SocketHandlers
        const send = vi.fn()
        const dashboard = new Dashboard((h): SocketLike => { handlers = h; return {start() {}, stop() {}, send} })
        dashboard.start()
        handlers.onMessage({type: 'action_menus', v: PROTOCOL_VERSION, disabled: false})
        const wrapper = mount(RepoList, {props: {view}, global: {plugins: [createAppRouter(createMemoryHistory())], provide: {[DASHBOARD]: dashboard}}})
        await wrapper.get('[data-container="alpha-1"]').trigger('click', {ctrlKey: true})
        const requests = () => send.mock.calls.map(call => call[0]).filter(m => m.type === 'get_bulk_actions')
        handlers.onMessage({type: 'bulk_actions', v: PROTOCOL_VERSION, request_id: requests().at(-1).request_id, actions: [{verb: 'restart', label: 'Restart'}]})
        const [row, other] = view.repos[0].containers
        await wrapper.setProps({view: {...view, repos: [{prefix: 'alpha', containers: [{...row, state: 'Stopped'}, other]}]}})
        handlers.onMessage({type: 'bulk_actions', v: PROTOCOL_VERSION, request_id: requests().at(-1).request_id, actions: []})
        await wrapper.vm.$nextTick()
        expect(wrapper.get('[role="toolbar"]').text()).toContain('No shared actions')
        expect(wrapper.get('[role="toolbar"]').text()).not.toContain('Restart')
    })

    it("expires missing selections without repeated requests and cleans up its timer", async () => {
        vi.useFakeTimers()
        try {
            updateSettings({containerFilter: 'all'})
            let handlers!: SocketHandlers
            const send = vi.fn()
            const dashboard = new Dashboard((h): SocketLike => { handlers = h; return {start() {}, stop() {}, send} })
            dashboard.start()
            handlers.onMessage({type: 'action_menus', v: PROTOCOL_VERSION, disabled: false})
            const wrapper = mount(RepoList, {props: {view}, global: {plugins: [createAppRouter(createMemoryHistory())], provide: {[DASHBOARD]: dashboard}}})
            await wrapper.get('[data-container="alpha-1"]').trigger('click', {ctrlKey: true})
            const requests = () => send.mock.calls.map(call => call[0]).filter(m => m.type === 'get_bulk_actions')
            const [, other] = view.repos[0].containers
            const missing = {...view, repos: [{prefix: 'alpha', containers: [other]}]}
            await wrapper.setProps({view: missing})
            await wrapper.setProps({view: {...missing, seq: 3, repos: [...missing.repos]}})
            expect(requests()).toHaveLength(1)
            await vi.advanceTimersByTimeAsync(9999)
            expect(wrapper.get('[role="toolbar"]').text()).toContain('1 selected')
            await vi.advanceTimersByTimeAsync(1)
            expect(wrapper.find('[role="toolbar"]').text()).not.toContain('1 selected')
            await wrapper.setProps({view})
            await wrapper.get('[data-container="alpha-1"]').trigger('click', {ctrlKey: true})
            await wrapper.setProps({view: missing})
            expect(vi.getTimerCount()).toBeGreaterThan(0)
            wrapper.unmount()
            expect(vi.getTimerCount()).toBe(0)
        } finally { vi.useRealTimers() }
    })

    it("groups a parent and its children and marks an orphan", async () => {
        const wrapper = mountList()
        const base = view.repos[0].containers[0]
        const parent = {...base, name: 'parent', cells: ['parent'], child_count: 2, orchestrator: true}
        const relation = {orchestrator: 'parent', orchestrator_short_name: 'parent', state: 'running', runner: null}
        const child = {...base, name: 'child', cells: ['child'], depth: 1, child: relation}
        const sibling = {...child, name: 'sibling', cells: ['sibling']}
        const orphan = {...child, name: 'orphan', cells: ['orphan'], child: {...relation, orchestrator: 'missing'}}
        await wrapper.setProps({view: {...view, repos: [{prefix: 'alpha', containers: [parent, child, sibling, orphan]}]}})
        const group = wrapper.get('[data-family]')
        expect(group.text()).toContain('2 children')
        expect(group.findAll('[data-container]').map(row => row.attributes('data-container'))).toEqual(['parent', 'child', 'sibling'])
        expect(wrapper.get('[data-container="orphan"] [data-card-name]').attributes('aria-description')).toContain('Child of parent')
        expect(wrapper.get('[data-container="child"]').find('[data-role-icon]').exists()).toBe(false)
        expect(wrapper.text()).not.toMatch(/[└⑂]/)
    })

    it("counts waiting containers in the heading without a page banner", async () => {
        const wrapper = mountList()
        const [first, second] = view.repos[0].containers
        const card = {sessions: [{agent: "codex", state: "waiting", activity_age_seconds: 1}, {agent: "claude", state: "waiting", activity_age_seconds: 2}], cpu: {percent: null, limit_cores: null, load_level: "ok" as const}, memory: {used_bytes: null, limit_bytes: null, load_level: "ok" as const}, git: {ahead: null, behind: null}}
        await wrapper.setProps({view: {...view, repos: [{prefix: "alpha", containers: [{...first, agent: "busy", card}, {...second, agent: "error:quota"}]}]}})
        expect(wrapper.text()).not.toContain("1 waiting for you")
        expect(wrapper.get("h2").text()).toContain("1 waiting")
        expect(wrapper.get("h2").text()).not.toContain("working")
        expect(wrapper.get("h2").text()).toContain("1 error")
    })

    it("updates the heading when waiting sessions appear or disappear", async () => {
        const wrapper = mountList()
        const [first, second] = view.repos[0].containers
        await wrapper.setProps({view: {...view, repos: [{prefix: "alpha", containers: [{...first, agent: null}, second]}]}})
        expect(wrapper.text()).not.toContain("waiting for you")
        const sessions = [{agent: "codex", state: "waiting", activity_age_seconds: 1}]
        const card = {sessions, cpu: {percent: null, limit_cores: null, load_level: "ok" as const}, memory: {used_bytes: null, limit_bytes: null, load_level: "ok" as const}, git: {ahead: null, behind: null}}
        await wrapper.setProps({view: {...view, repos: [{prefix: "alpha", containers: [{...first, agent: null, card}, {...second, agent: "waiting", card}]}]}})
        expect(wrapper.get("h2").text()).toContain("2 waiting")
    })

    it('uses waiting-first precedence for the heading with mixed sessions', async () => {
        const wrapper = mountList()
        const first = view.repos[0].containers[0]
        const card = {sessions: [{agent: 'one', state: 'error:quota', activity_age_seconds: 1}, {agent: 'two', state: 'waiting', activity_age_seconds: 2}], cpu: {percent: null, limit_cores: null, load_level: 'ok' as const}, memory: {used_bytes: null, limit_bytes: null, load_level: 'ok' as const}, git: {ahead: null, behind: null}}
        await wrapper.setProps({view: {...view, repos: [{prefix: 'alpha', containers: [{...first, agent: 'error:quota', card}]}]}})
        expect(wrapper.get('h2').text()).toContain('1 waiting')
        expect(wrapper.get('h2').text()).not.toContain('error')
        // The marks keep the core's urgency order, an API error first.
        expect(wrapper.findAll('[data-agent-pill] [data-state]').map(pill => pill.attributes('data-state'))).toEqual(['error', 'waiting'])
        expect(wrapper.get('li.row').classes()).not.toContain('attention')
    })

    it("keeps surviving cards in reading order across snapshots and filter changes", async () => {
        updateSettings({containerFilter: "active"})
        const wrapper = mountList()
        const [a, b] = view.repos[0].containers
        const c = {...b, name: "alpha-3"}
        const snapshot = (rows: FrontPageView["repos"][number]["containers"], visible: string[]) => ({...view, repos: [{prefix: "alpha", containers: rows}], filters: {active: {visible, context: [], aggregate: {hidden_repositories: 0, quiet_containers: 1, stopped: 1}}}})
        await wrapper.setProps({view: snapshot([a, b], [a.name])})
        await wrapper.setProps({view: snapshot([b, a, c], [a.name, c.name])})
        expect(wrapper.findAll("li.row").map(r => r.attributes("data-container"))).toEqual([a.name, c.name])
        updateSettings({containerFilter: "all"})
        await wrapper.vm.$nextTick()
        expect(wrapper.findAll("li.row").map(r => r.attributes("data-container"))).toEqual([a.name, b.name, c.name])
        await wrapper.setProps({view: snapshot([c, b, a], [a.name, c.name])})
        expect(wrapper.findAll("li.row").map(r => r.attributes("data-container"))).toEqual([a.name, b.name, c.name])
    })

    it("moves stopped roots behind running ones on live state changes without splitting families", async () => {
        const wrapper = mountList()
        const base = view.repos[0].containers[0]
        const parent = {...base, name: "parent", state: "Running", depth: 0}
        const child = {...base, name: "child", state: "Running", depth: 1}
        const other = {...base, name: "other", state: "Running", depth: 0}
        const snapshot = (containers: typeof base[]) => ({...view, repos: [{prefix: "alpha", containers}]})
        await wrapper.setProps({view: snapshot([parent, child, other])})
        await wrapper.setProps({view: snapshot([other, {...parent, state: "Stopped"}, child])})
        expect(wrapper.findAll("li.row").map(row => row.attributes("data-container"))).toEqual(["other", "parent", "child"])
    })

    it('keeps creating roots in the running partition and re-partitions failed creates', async () => {
        const wrapper = mountList()
        const base = view.repos[0].containers[0]
        const creating = {...base, name: 'creating', state: '—', create_phase: 'cloning'}
        const running = {...base, name: 'running', state: 'Running'}
        const stopped = {...base, name: 'stopped', state: 'Stopped'}
        const snapshot = (containers: FrontPageView['repos'][number]['containers']) => ({...view, repos: [{prefix: 'alpha', containers}]})
        await wrapper.setProps({view: snapshot([running, stopped])})
        await wrapper.setProps({view: snapshot([creating, running, stopped])})
        const names = () => wrapper.findAll('[data-container]').map(row => row.attributes('data-container'))
        expect(names()).toEqual(['creating', 'running', 'stopped'])
        await wrapper.setProps({view: snapshot([{...creating, create_phase: null, phase: 'failed'}, running, stopped])})
        expect(names()).toEqual(['running', 'creating', 'stopped'])
    })

    it("keeps arriving descendants contiguous while preserving root and sibling reading order", async () => {
        const wrapper = mountList()
        const base = view.repos[0].containers[0]
        const parent = {...base, name: "parent", depth: 0}
        const unrelated = {...base, name: "unrelated", depth: 0}
        const child = {...base, name: "child", depth: 1}
        const sibling = {...child, name: "sibling"}
        const grandchild = {...child, name: "grandchild", depth: 2}
        const snapshot = (containers: typeof base[]) => ({...view, repos: [{prefix: "alpha", containers}]})
        const names = () => wrapper.findAll("li.row").map(row => row.attributes("data-container"))
        await wrapper.setProps({view: snapshot([parent, unrelated])})
        await wrapper.setProps({view: snapshot([parent, child, unrelated])})
        expect(names()).toEqual(["parent", "child", "unrelated"])
        // Depth is the tree protocol, including rows without orchestration metadata.
        await wrapper.setProps({view: snapshot([unrelated, parent, sibling, child, grandchild])})
        expect(names()).toEqual(["parent", "child", "grandchild", "sibling", "unrelated"])
        await wrapper.setProps({view: snapshot([unrelated, parent, sibling, child, grandchild])})
        expect(names()).toEqual(["parent", "child", "grandchild", "sibling", "unrelated"])
        wrapper.unmount()
    })

    it("shows one aggregate footer and reveals all repositories", async () => {
        updateSettings({containerFilter: "active"})
        const wrapper = mountList()
        await wrapper.setProps({view: {...view, filters: {active: {visible: ["alpha-1"], context: [], aggregate: {hidden_repositories: 1, quiet_containers: 2, stopped: 2}}}, repos: [view.repos[0], {prefix: "beta", containers: [{...view.repos[0].containers[1], name: "beta-1"}]}]}})
        expect(wrapper.find('[data-repo="beta"]').exists()).toBe(false)
        expect(wrapper.get('footer').text()).toContain("1 repository hidden · 2 quiet containers · 2 stopped")
        await wrapper.get('footer button').trigger("click")
        expect(wrapper.find('[data-container="beta-1"]').exists()).toBe(true)
        expect(wrapper.find('footer').exists()).toBe(false)
    })

    it.each([{hidden_repositories: 1, quiet_containers: 0, stopped: 0}, {hidden_repositories: 0, quiet_containers: 2, stopped: 0}])('omits zero aggregate terms', async aggregate => {
        updateSettings({containerFilter: 'active'})
        const wrapper = mountList()
        await wrapper.setProps({view: {...view, filters: {active: {visible: ['alpha-1'], context: [], aggregate}}}})
        expect(wrapper.get('footer').text()).not.toMatch(/0 (quiet|repositor|stopped)/)
        wrapper.unmount()
    })

    it("expands quiet containers locally on the repository page", async () => {
        updateSettings({containerFilter: "active"})
        const local = {...view, repos: [view.repos[0]], filters: {active: {visible: [], context: []}}}
        const wrapper = mount(RepoList, {props: {view: local, showHeadings: false}, global: {plugins: [createAppRouter(createMemoryHistory())]}})
        const button = wrapper.findAll('button').find(item => item.text().includes('2 quiet containers'))!
        expect(button.text()).toContain('1 stopped')
        expect(wrapper.findAll('li.row')).toHaveLength(0)
        await button.trigger('click')
        expect(wrapper.findAll('li.row')).toHaveLength(2)
        expect(button.attributes('aria-expanded')).toBe('true')
        await button.trigger('click')
        expect(wrapper.findAll('li.row')).toHaveLength(0)
        expect(localStorage.getItem('jailbee.containerFilter')).toBe('active')
    })

    it("shows structured card metrics and links the card to its container view", async () => {
        const wrapper = mountList()
        const row = {...view.repos[0].containers[0], card: {
            sessions: [{agent: "claude", state: "waiting", activity_age_seconds: 300}, {agent: "codex", state: "busy", activity_age_seconds: 60}],
            cpu: {percent: 125, limit_cores: 2, load_level: "mid" as const},
            memory: {used_bytes: 1073741824, limit_bytes: 2147483648, load_level: "hi" as const},
            git: {ahead: 3, behind: 2},
        }}
        await wrapper.setProps({view: {...view, repos: [{prefix: "alpha", containers: [row]}]}})
        const card = wrapper.get('[data-container="alpha-1"]')
        expect(card.text()).toContain("1.25/2")
        expect(card.get('[data-resource-action="memory"]').text()).toBe("1G")
        expect(card.text()).toContain("↑3")
        expect(card.text()).toContain("↓2")
        expect(card.findAll('[data-agent-pill] [data-state]').length).toBe(2)
        expect(card.get("[data-card-name]").attributes("href")).toBe("/containers/alpha-1")
        expect(card.find("dl").exists()).toBe(false)
    })

    it("keeps a row phase over a stopped state and renders its words with a vector icon", async () => {
        const wrapper = mountList()
        const stopped = {...view.repos[0].containers[0], state: "Stopped", phase: "booting"}
        await wrapper.setProps({view: {...view, repos: [{prefix: "alpha", containers: [stopped]}]}})
        const row = wrapper.get('[data-container="alpha-1"]')
        const phase = row.get('[data-status="booting"]')
        expect(phase.attributes("aria-label")).toBe("booting")
        expect(phase.find('svg[aria-hidden="true"]').exists()).toBe(true)
        expect(row.find('[data-status="stopped"]').exists()).toBe(false)
        expect(row.find('[data-status="waiting"]').exists()).toBe(false)
        expect(row.get("a").attributes("href")).toBe("/containers/alpha-1")
    })

    it("shows the container's state", async () => {
        const wrapper = mountList()
        for (const state of ["Running", "Frozen"]) {
            await wrapper.setProps({view: {...view, repos: [{prefix: "alpha", containers: [
                {...view.repos[0].containers[0], state, phase: null, agent: null},
            ]}]}})
            expect(wrapper.get("li.row .status-chip").attributes("data-status")).toBe(state.toLowerCase())
        }
        expect(wrapper.get('.status-chip[data-status="frozen"]').attributes('aria-label')).toBe("frozen")
    })

    it("switches persisted filters, retains context, hides empty repos and follows live membership", async () => {
        const wrapper = mountList()
        const parent = {...view.repos[0].containers[0], agent: null, state: "Stopped"}
        const child = {...view.repos[0].containers[1], depth: 1, state: "Running", agent: "busy"}
        const filteredView = {...view, repos: [{prefix: "alpha", containers: [parent, child]}, view.repos[1]],
            filters: {running: {visible: [child.name, parent.name], context: [parent.name]},
                active: {visible: [child.name, parent.name], context: [parent.name]}}}
        await wrapper.setProps({view: filteredView})
        await chooseFilter(wrapper, 'Active')
        expect(wrapper.find('button[aria-label="Container filter: Active"]').exists()).toBe(true)
        expect(wrapper.findAll("section.repo")).toHaveLength(1)
        expect(wrapper.findAll("li.row")[0].attributes("data-context")).toBe("true")
        expect(wrapper.findAll("li.row")[0].classes()).not.toContain("filter-context")
        expect(wrapper.findAll("li.row")[1].classes()).toContain("nested")
        expect(localStorage.getItem("jailbee.containerFilter")).toBe("active")
        await wrapper.setProps({view: {...filteredView, filters: {...filteredView.filters,
            active: {visible: [], context: []}}}})
        expect(wrapper.findAll("li.row")).toHaveLength(0)
        expect(wrapper.get('.filter-notice').text()).toBe("Showing: Active · show all")
        expect(wrapper.find('.filters').exists()).toBe(false)
        expect(wrapper.find('.filter-marker').exists()).toBe(false)
        await chooseFilter(wrapper, 'Running')
        expect(wrapper.findAll("li.row")).toHaveLength(2)
        await chooseFilter(wrapper, 'All')
        expect(wrapper.findAll("section.repo")).toHaveLength(2)
        expect(wrapper.find(".filter-context").exists()).toBe(false)
        expect(wrapper.find(".filter-notice").exists()).toBe(false)
        expect(wrapper.find(".filter-marker").exists()).toBe(false)
    })

    it.each(["active", "running"] as const)("hides a repository without containers under %s even with repository actions, and shows it under All", async mode => {
        const dashboard = new Dashboard(() => ({start() {}, stop() {}, send() {}}))
        dashboard.state.actionsDisabled = false
        dashboard.state.repositoryMenus = {empty: [{id: "new", label: "New container", section: "", danger: false}], alpha: []}
        const filtered = {...view, filters: {[mode]: {visible: ["alpha-1"], context: [], aggregate: {hidden_repositories: 1, quiet_containers: 1, stopped: 1}}}}
        updateSettings({containerFilter: mode})
        const wrapper = mount(RepoList, {props: {view: filtered}, global: {plugins: [createAppRouter(createMemoryHistory())], provide: {[DASHBOARD as symbol]: dashboard}}})
        expect(wrapper.findAll("section.repo").map(s => s.attributes("data-repo"))).toEqual(["alpha"])
        expect(wrapper.get("footer").text()).toContain("1 repository hidden")
        updateSettings({containerFilter: "all"})
        await wrapper.vm.$nextTick()
        expect(wrapper.findAll("section.repo").map(s => s.attributes("data-repo"))).toEqual(["alpha", "empty"])
    })

    it("keeps a repository that holds only an orchestrator ancestor as context under a filter", async () => {
        const parent = {...view.repos[0].containers[0], agent: null, state: "Stopped"}
        const child = {...view.repos[0].containers[1], depth: 1, state: "Running", agent: "busy"}
        updateSettings({containerFilter: "active"})
        const wrapper = mount(RepoList, {props: {view: {...view, repos: [{prefix: "alpha", containers: [parent, child]}, {prefix: "beta", containers: [{...parent, name: "beta-1"}]}],
            filters: {active: {visible: ["alpha-1", "alpha-2", "beta-1"], context: ["beta-1"]}}}}, global: {plugins: [createAppRouter(createMemoryHistory())]}})
        expect(wrapper.findAll("section.repo").map(s => s.attributes("data-repo"))).toEqual(["alpha", "beta"])
    })

    it("lets the front page omit the filter notice without changing repository lists", async () => {
        updateSettings({containerFilter: "active"})
        const wrapper = mount(RepoList, {props: {view}, global: {plugins: [createAppRouter(createMemoryHistory())]}})
        expect(wrapper.text()).toContain("Showing: Active")
        await wrapper.setProps({showFilterNotice: false})
        expect(wrapper.text()).not.toContain("Showing:")
    })

    it("uses the filtered tree layout for the only visible sibling", async () => {
        const wrapper = mountList()
        const parent = view.repos[0].containers[0]
        const children = ["a", "b", "c"].map(suffix => ({...view.repos[0].containers[1],
            name: `alpha-${suffix}`, depth: 1,
            child: {orchestrator: parent.name, orchestrator_short_name: "1", state: "working", runner: null}}))
        await wrapper.setProps({view: {...view, repos: [{prefix: "alpha", containers: [parent, ...children]}],
            filters: {active: {visible: [parent.name, "alpha-b"], context: [parent.name]}}}})
        await chooseFilter(wrapper, 'Active')
        expect(wrapper.get('[data-family] [data-container="alpha-b"]').text()).not.toMatch(/[└├⑂]/)
        await chooseFilter(wrapper, 'All')
        expect(wrapper.get('[data-family] [data-container="alpha-b"]').text()).not.toMatch(/[└├⑂]/)
    })

    it("explains recent-idle membership with a bright idle mark beside a more urgent one", async () => {
        const wrapper = mountList()
        const base = view.repos[0].containers[0]
        const sessions = [{agent: "claude", state: "idle", activity_age_seconds: 300, recent_idle: true}, {agent: "claude", state: "waiting", activity_age_seconds: 60}]
        const fresh = {...base, agent: "waiting", agent_recent_idle: "5m", card: {sessions, cpu: {percent: null, limit_cores: null, load_level: "ok" as const}, memory: {used_bytes: null, limit_bytes: null, load_level: "ok" as const}, git: {ahead: null, behind: null}}}
        await wrapper.setProps({view: {...view, repos: [{prefix: "alpha", containers: [fresh]}]}})
        const marks = wrapper.findAll("[data-agent-pill] [data-state]")
        expect(marks.map(p => [p.attributes("data-state"), p.attributes("data-recent") ?? null])).toEqual([["waiting", null], ["idle", "true"]])
    })

    it("visibly nests children and shows orchestration facts without colour", async () => {
        const wrapper = mountList()
        const parent = {...view.repos[0].containers[0], orchestrator: true, child_count: 2}
        const child = {...view.repos[0].containers[1], depth: 1,
            child: {orchestrator: parent.name, orchestrator_short_name: "1", state: "done", runner: "codex/opus"}}
        await wrapper.setProps({view: {...view, repos: [{prefix: "alpha", containers: [parent, child]}]}})
        const group = wrapper.get('[data-family]')
        expect(group.text()).toContain('2 children')
        expect(group.findAll('li.row').map(row => row.attributes('data-container'))).toEqual([parent.name, child.name])
    })

    it("keeps an absent orchestrator's child visible with its short name", async () => {
        const wrapper = mountList()
        const orphan = {...view.repos[0].containers[1], child: {
            orchestrator: "alpha-missing-parent", orchestrator_short_name: "missing-parent", state: "working", runner: null,
        }}
        await wrapper.setProps({view: {...view, repos: [{prefix: "alpha", containers: [orphan]}]}})
        const row = wrapper.get("li.row")
        expect(row.classes()).not.toContain("nested")
        expect(row.get("[data-card-name]").attributes("aria-description")).toContain("Child of missing-parent")
    })

    it("finds a listed orchestrator in another repository, including a repo-only view", async () => {
        const wrapper = mountList()
        const parent = view.repos[0].containers[0]
        const child = {...view.repos[0].containers[1], name: "beta-task", child: {
            orchestrator: parent.name, orchestrator_short_name: "1", state: "working", runner: null,
        }}
        const beta = {prefix: "beta", containers: [child]}
        await wrapper.setProps({view: {...view, repos: [view.repos[0], beta]}})
        expect(wrapper.find('[data-container="beta-task"] [data-role-icon]').exists()).toBe(false)
        await wrapper.setProps({view: {...view, repos: [beta]}})
        expect(wrapper.get('[data-container="beta-task"] [data-card-name]').attributes("aria-description")).toContain("Child of 1\n")
        await wrapper.setProps({view: {...view, repos: [beta]}, listedContainers: [parent.name, child.name]})
        expect(wrapper.find('[data-container="beta-task"] [data-role-icon]').exists()).toBe(false)
    })

    it("labels a hidden orchestrator without creating a link", async () => {
        const wrapper = mountList()
        const child = {...view.repos[0].containers[1], child: {
            orchestrator: null, orchestrator_short_name: "hidden orchestrator", state: "working", runner: null,
        }}
        await wrapper.setProps({view: {...view, repos: [{prefix: "alpha", containers: [child]}]}})
        expect(wrapper.find("[data-role-icon]").exists()).toBe(true)
        expect(wrapper.get("[data-card-name]").attributes("aria-description")).toContain("Child of hidden orchestrator")
        expect(wrapper.findAll("a").filter(link => link.text().includes("hidden orchestrator"))).toEqual([])
    })

    it("groups containers under a heading per repository", () => {
        const wrapper = mountList()
        const repos = wrapper.findAll("section.repo")
        expect(repos.map((r) => r.get("h2 a").text())).toEqual(["alpha", "empty"])
        expect(repos[0].findAll("li").map((li) => li.attributes("data-container"))).toEqual([
            "alpha-1",
            "alpha-2",
        ])
        expect(repos[1].text()).toContain("No containers.")
    })

    it("links each repository heading to its session list", () => {
        const links = mountList().findAll("h2 a")
        expect(links.map((a) => a.attributes("href"))).toEqual(["/repos/alpha", "/repos/empty"])
    })

    it("links each container's name to its container view", () => {
        const links = mountList().findAll("li.row a.list-row-link")
        expect(links.map((a) => a.attributes("href"))).toEqual([
            "/containers/alpha-1",
            "/containers/alpha-2",
        ])
    })

    it("marks the agent state so a waiting agent stands out", () => {
        const wrapper = mountList()
        const rows = wrapper.findAll("li.row")
        expect(rows[0].attributes("data-agent")).toBe("waiting")
        expect(rows[0].find('[data-status="waiting"]').exists()).toBe(false)
        expect(rows[1].attributes("data-agent")).toBeUndefined()
        expect(rows[1].find('.status-chip:not([data-status="stopped"]):not([data-plain])').exists()).toBe(false)
    })

    it("words an API-error agent state and styles it like a waiting one", async () => {
        const wrapper = mountList()
        const stuck = {...view.repos[0].containers[0], agent: "error:quota"}
        await wrapper.setProps({view: {...view, repos: [{prefix: "alpha", containers: [stuck]}]}})
        const row = wrapper.get("li.row")
        expect(row.attributes("data-agent")).toBe("error")
        expect(row.find('[data-status="error"]').exists()).toBe(false)
    })

    it("marks each row with its row phase and state for the theme to style", () => {
        const rows = mountList().findAll("li.row")
        expect(rows[0].attributes("data-phase")).toBe("booting")
        expect(rows[0].attributes("data-state")).toBe("Running")
        expect(rows[1].attributes("data-phase")).toBeUndefined()
        expect(rows[1].attributes("data-state")).toBe("Stopped")
    })

    it("names the phase and stopped state in text so neither relies on colour (e-ink)", () => {
        const rows = mountList().findAll("li.row")
        expect(rows[0].get('[data-status="booting"]').attributes('aria-label')).toBe("booting")
        expect(rows[1].get('[data-status="stopped"]').attributes('aria-label')).toBe("stopped")
    })

    it('uses the pointer for right-click and the button after reopening', async () => {
        const dashboard = new Dashboard(() => ({start() {}, stop() {}, send: vi.fn()}))
        dashboard.state.actionMenus['alpha-1'] = [{id: 'start', label: 'Start', section: '', danger: false}]
        const wrapper = mount(RepoList, {attachTo: document.body, props: {layout: 'list', view},
            global: {plugins: [createAppRouter(createMemoryHistory())], provide: {[DASHBOARD]: dashboard}}})
        await wrapper.get('tr[data-container="alpha-1"]').trigger('contextmenu', {button: 2, clientX: 120, clientY: 160})
        await flushPromises()
        const actions = wrapper.findAllComponents(ContainerActions).find(c => c.props('name') === 'alpha-1')!
        expect(actions.props('pointer')).toEqual({x: 120, y: 160})
        await userEvent.setup().keyboard('{Escape}')
        await flushPromises()
        expect(actions.props('pointer')).toBeUndefined()
        await wrapper.get('tr[data-container="alpha-1"] button[aria-label="Actions for alpha-1"]').trigger('click')
        await flushPromises()
        expect(getByRole(document.body, 'menu', {name: 'Actions for alpha-1'})).toBeTruthy()
        expect(actions.props('pointer')).toBeUndefined()
    })

    it('allows a keyboard context menu after a touch tap on the same row', async () => {
        const dashboard = new Dashboard(() => ({start() {}, stop() {}, send: vi.fn()}))
        dashboard.state.actionsDisabled = false
        dashboard.state.actionMenus['alpha-1'] = [{id: 'start', label: 'Start', section: '', danger: false}]
        const wrapper = mount(RepoList, {attachTo: document.body, props: {layout: 'list', view},
            global: {plugins: [createAppRouter(createMemoryHistory())], provide: {[DASHBOARD]: dashboard}}})
        const cell = wrapper.get('tr[data-container="alpha-1"] td').element
        cell.dispatchEvent(new PointerEvent('pointerdown', {pointerType: 'touch', bubbles: true}))
        cell.dispatchEvent(new PointerEvent('pointerup', {pointerType: 'touch', bubbles: true}))
        cell.dispatchEvent(new PointerEvent('contextmenu', {bubbles: true, cancelable: true, button: -1}))
        await flushPromises()
        expect(getByRole(document.body, 'menu', {name: 'Actions for alpha-1'})).toBeTruthy()
    })

    it('reaches the summary card by keyboard, which keeps its own menu', async () => {
        const dashboard = new Dashboard(() => ({start() {}, stop() {}, send: vi.fn()}))
        dashboard.state.actionMenus['alpha-1'] = [{id: 'start', label: 'Start', section: '', danger: false}]
        const wrapper = mount(RepoList, {attachTo: document.body, props: {layout: 'list', view},
            global: {plugins: [createAppRouter(createMemoryHistory())], provide: {[DASHBOARD]: dashboard}}})
        await wrapper.get('tr[data-container="alpha-1"]').trigger('contextmenu', {button: 2, clientX: 120, clientY: 160})
        await flushPromises()
        const menu = getByRole(document.body, 'menu', {name: 'Actions for alpha-1'})
        const card = menu.querySelector('.ui-menu-summary-card[data-container="alpha-1"]')!
        expect(getByRole(card as HTMLElement, 'button', {name: 'Actions for alpha-1'})).toBeTruthy()
        const action = getByRole(menu, 'menuitem', {name: 'Start'})
        action.focus()
        await userEvent.setup().keyboard('{ArrowDown}')
        expect(document.activeElement).toBe(card.querySelector('a.list-row-link'))
    })


})
