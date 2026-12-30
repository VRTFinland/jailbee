import {flushPromises, mount} from '@vue/test-utils'
import {getByRole, queryByRole} from '@testing-library/dom'
import userEvent from '@testing-library/user-event'
import {afterEach, beforeEach, describe, expect, it, vi} from 'vitest'
import {createMemoryHistory} from 'vue-router'
import {defineComponent, ref} from 'vue'
import ReaderShortcuts from './ReaderShortcuts.vue'
import {DASHBOARD, Dashboard} from '../dashboard'
import type {FrontPageView} from '../protocol'
import {createAppRouter} from '../router'
import {setToken} from '../api'
import {reloadSettings} from '../settings'
import {sessionLock, type LockStatus} from '../sessionLock'
import {containerMenuItems, repositoryMenuItems, seedContextMenus} from '../test-data/contextMenus'
import RepoList from './RepoList.vue'
import ContainerActions from './ContainerActions.vue'
import {useContextActions} from '../composables/contextActions'

const mounted: ReturnType<typeof mount>[] = []
const view: FrontPageView = {seq: 1, gathered_at: '2026-12-03T12:00:00Z', stale: false, stale_reason: null, columns: [], repos: [
    {prefix: 'alpha', containers: [{name: 'box', short_name: 'box', cells: ['box'], state: 'Running', agent: null,
        phase: null, depth: 0, orchestrator: false, child_count: 0, child: null}]},
]}
const status = (state: LockStatus['state']): LockStatus => ({state, idle_seconds: 600, forced: false, device_name: 'Browser'})

beforeEach(() => { reloadSettings(); sessionLock.reset() })
afterEach(() => {
    vi.useRealTimers()
    vi.unstubAllGlobals()
    mounted.splice(0).forEach(wrapper => wrapper.unmount())
    document.body.innerHTML = ''
    sessionLock.reset()
})

async function openGlobal(surface: 'card' | 'repository') {
    const dashboard = new Dashboard(() => ({start() {}, stop() {}, send() {}}))
    seedContextMenus(dashboard)
    const router = createAppRouter(createMemoryHistory())
    await router.push('/')
    await router.isReady()
    const shortcutsOpen = ref(false)
    const wrapper = mount(defineComponent({
        components: {RepoList, ReaderShortcuts},
        setup: () => ({view, shortcutsOpen}),
        template: '<RepoList :view="view" /><ReaderShortcuts v-model:open="shortcutsOpen" />',
    }), {attachTo: document.body,
        global: {plugins: [router], provide: {[DASHBOARD]: dashboard,
            'open-shortcuts': () => { shortcutsOpen.value = true },
        }}})
    mounted.push(wrapper)
    const user = userEvent.setup()
    await user.click(getByRole(document.body, 'button', {name: surface === 'card' ? 'Actions for box' : 'Actions for repository alpha'}))
    await flushPromises()
    await user.click(getByRole(document.body, 'menuitem', {name: /^Global/}))
    await flushPromises()
    return {user, dashboard}
}

it('opens a child card from a container action submenu', async () => {
    setToken('session')
    const dashboard = new Dashboard(() => ({start() {}, stop() {}, send() {}}))
    const parent = view.repos[0]!.containers[0]!
    const child = {...parent, name: 'child', short_name: 'child'}
    const child2 = {...parent, name: 'child2', short_name: 'child2'}
    dashboard.state.view = {...view, repos: [{prefix: 'alpha', containers: [parent]}, {prefix: 'beta', containers: [child, child2]}]}
    dashboard.state.actionMenus.box = [{label: 'Child containers (2)', items: [], child_containers: ['child', 'child2']}]
    dashboard.state.actionMenus.child = [{label: 'Child tools', items: [{id: 'child-inspect', label: 'Inspect child', section: '', danger: false}]}]
    const router = createAppRouter(createMemoryHistory())
    await router.push('/')
    const wrapper = mount(ContainerActions, {attachTo: document.body, props: {name: 'box'}, global: {plugins: [router], provide: {[DASHBOARD]: dashboard}}})
    mounted.push(wrapper)
    const user = userEvent.setup()
    await user.click(getByRole(document.body, 'button', {name: 'Actions for box'}))
    const origin = getByRole(document.body, 'menuitem', {name: 'Child containers (2)'})
    await user.click(origin)
    const card = document.querySelector('[data-container="child"]')!
    const link = card.querySelector<HTMLElement>('.list-row-link')!
    expect(document.activeElement).toBe(link)
    await user.keyboard('{ArrowDown}')
    expect(document.activeElement).not.toBe(link)
    expect(document.activeElement?.closest('[data-container]')).toBeTruthy()
    await user.keyboard('{Escape}')
    const restored = getByRole(document.body, 'menuitem', {name: 'Child containers (2)'})
    expect(document.activeElement).toBe(restored)
    await user.click(restored)
    await user.click(document.querySelector('[data-container="child"] .list-row-link')!)
    await flushPromises()
    expect(router.currentRoute.value.path).toBe('/')
    await user.click(getByRole(document.body, 'menuitem', {name: 'Child tools'}))
    const run = vi.spyOn(dashboard, 'runMenuItem')
    await user.click(getByRole(document.body, 'menuitem', {name: 'Inspect child'}))
    expect(run).toHaveBeenCalledWith('child-inspect')
})

it.each(['parent', 'child'] as const)('dispatches the %s row while the child flyout is open', async target => {
    vi.stubGlobal('matchMedia', (media: string) => ({media, matches: media.includes('pointer: fine'), addEventListener() {}, removeEventListener() {}}))
    const dashboard = new Dashboard(() => ({start() {}, stop() {}, send() {}}))
    const parent = view.repos[0]!.containers[0]!
    const child = {...parent, name: 'child', short_name: 'child', cells: ['child']}
    dashboard.state.view = {...view, repos: [{prefix: 'alpha', containers: [parent, child]}]}
    const leaf = (name: string) => ({id: `${name}-inspect`, label: `Inspect ${name}`, section: '', danger: false})
    dashboard.state.actionMenus.box = [{label: 'Child containers', items: [], child_containers: ['child']}, leaf('parent')]
    dashboard.state.actionMenus.child = [{label: 'Child tools', items: [leaf('child')]}]
    const router = createAppRouter(createMemoryHistory())
    await router.push('/')
    mounted.push(mount(ContainerActions, {attachTo: document.body, props: {name: 'box'}, global: {plugins: [router], provide: {[DASHBOARD]: dashboard}}}))
    const user = userEvent.setup()
    await user.click(getByRole(document.body, 'button', {name: 'Actions for box'}))
    await user.click(getByRole(document.body, 'menuitem', {name: 'Child containers'}))
    await user.click(getByRole(document.body, 'button', {name: 'child'}))
    await user.click(getByRole(document.body, 'menuitem', {name: 'Child tools'}))
    expect(getByRole(document.body, 'menuitem', {name: 'Inspect child'})).toBeTruthy()
    const run = vi.spyOn(dashboard, 'runMenuItem')
    await user.click(getByRole(document.body, 'menuitem', {name: `Inspect ${target}`}))
    expect(run).toHaveBeenCalledExactlyOnceWith(`${target}-inspect`)
})

it.each(['mounts', 'egress'] as const)('keeps the child %s dialog open after the header closes its menu', async part => {
    const dashboard = new Dashboard(() => ({start() {}, stop() {}, send() {}}))
    vi.spyOn(dashboard, 'actionView').mockReturnValue(() => {})
    const parent = view.repos[0]!.containers[0]!
    const child = {...parent, name: 'child', short_name: 'child', card: {
        cpu: {percent: null, limit_cores: null, load_level: 'ok' as const},
        memory: {used_bytes: null, limit_bytes: null, load_level: 'ok' as const},
        git: {ahead: null, behind: null}, sessions: [],
        exceptions: {loose: false, loose_seconds_left: null, egress: ['docs.example.test'], mounts: [{kind: 'docs', letter: 'D', attached: true, configured: true, level: 'hour' as const, seconds_left: 100}]},
    }}
    dashboard.state.view = {...view, repos: [{prefix: 'alpha', containers: [parent, child]}]}
    dashboard.state.actionMenus.box = [{label: 'Child containers (1)', items: [], child_containers: ['child']}]
    dashboard.state.actionMenus.child = [{id: part, label: part, view: part, section: '', danger: false}]
    dashboard.state.cardActions.child = [{id: part, label: part, view: part, section: '', danger: false, quick: part}]
    const router = createAppRouter(createMemoryHistory())
    await router.push('/')
    const openMounts = vi.fn()
    const wrapper = mount(ContainerActions, {attachTo: document.body, props: {name: 'box'}, global: {plugins: [router], provide: {[DASHBOARD]: dashboard, 'open-mounts': openMounts}}})
    mounted.push(wrapper)
    const user = userEvent.setup()
    await user.click(getByRole(document.body, 'button', {name: 'Actions for box'}))
    await user.click(getByRole(document.body, 'menuitem', {name: 'Child containers (1)'}))
    await user.click(getByRole(document.body, 'button', {name: 'child'}))
    if (part === 'mounts') {
        await user.click(getByRole(document.body, 'button', {name: '1 of 1 optional mounts attached'}))
        await user.click(getByRole(document.body, 'button', {name: 'All mount details'}))
    } else await user.click(getByRole(document.body, 'button', {name: '1 extra egress entry'}))
    await flushPromises()
    expect(queryByRole(document.body, 'menu')).toBeNull()
    if (part === 'mounts') expect(openMounts).toHaveBeenCalledExactlyOnceWith('child')
    else expect(getByRole(document.body, 'dialog', {name: 'Egress for child'})).toBeTruthy()
})

it('restarts the open session in its container and follows the replacement', async () => {
    setToken('session')
    vi.stubGlobal('fetch', vi.fn(async () => Response.json({mode: 'dashboard'})))
    const dashboard = new Dashboard(() => ({start() {}, stop() {}, send() {}}))
    dashboard.state.connected = true
    dashboard.state.view = { ...view, repos: [{...view.repos[0]!, containers: [{...view.repos[0]!.containers[0]!, card: {sessions: [{agent: 'claude', state: 'idle', session_id: 'old', activity_age_seconds: 1}], cpu: {percent: null, limit_cores: null, load_level: 'ok'}, memory: {used_bytes: null, limit_bytes: null, load_level: 'ok'}, git: {ahead: null, behind: null}}}]}]}
    const restart = vi.spyOn(dashboard, 'restartAgentSession').mockResolvedValue({entryId: 7})
    const menu = vi.spyOn(dashboard, 'runMenuItemTracked')
    const router = createAppRouter(createMemoryHistory())
    await router.push('/repos/alpha/sessions/claude/old')
    vi.useFakeTimers()
    const wrapper = mount(defineComponent({setup: () => useContextActions(), template: '<div />'}), {global: {plugins: [router], provide: {[DASHBOARD]: dashboard}}})
    mounted.push(wrapper)
    wrapper.vm.select({id: 'restart', label: 'Restart session', section: '', danger: false, view: 'restart-session'}, 'box')
    expect(restart).toHaveBeenCalledWith('box', 'old')
    expect(menu).not.toHaveBeenCalled()
    const id = '11111111-1111-4111-8111-111111111111'
    dashboard.state.actionEntries = [{entry_id: 7, argv: [], target: 'box', origin: '', state: 'done', finished: true, status: 0, output: JSON.stringify({jailbee_agent_restart: {container: 'box', session_id: id}})}]
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue(new Response(JSON.stringify({repo: 'alpha', sessions: [{agent: 'claude', session_id: id, live: true}]}), {status: 200})))
    await vi.advanceTimersByTimeAsync(1500)
    await flushPromises()
    expect(router.currentRoute.value.params.sessionId).toBe(id)
    vi.useRealTimers()
    vi.unstubAllGlobals()
})

it('keeps the container menu restart for another container', async () => {
    setToken('session')
    vi.stubGlobal('fetch', vi.fn(async () => Response.json({mode: 'dashboard'})))
    const dashboard = new Dashboard(() => ({start() {}, stop() {}, send() {}}))
    dashboard.state.view = view
    const menu = vi.spyOn(dashboard, 'runMenuItemTracked').mockResolvedValue({reason: 'Cancelled'})
    const restart = vi.spyOn(dashboard, 'restartAgentSession')
    const router = createAppRouter(createMemoryHistory())
    await router.push('/repos/alpha/sessions/claude/old')
    const wrapper = mount(defineComponent({setup: () => useContextActions(), template: '<div />'}), {global: {plugins: [router], provide: {[DASHBOARD]: dashboard}}})
    mounted.push(wrapper)
    wrapper.vm.select({id: 'restart', label: 'Restart session', section: '', danger: false, view: 'restart-session'}, 'other')
    expect(menu).toHaveBeenCalledWith('restart', {label: 'Restart session', target: 'other', restart: true})
    expect(restart).not.toHaveBeenCalled()
    await flushPromises()
    vi.unstubAllGlobals()
})

it('reports a restart without its container target', async () => {
    const dashboard = new Dashboard(() => ({start() {}, stop() {}, send() {}}))
    const restart = vi.spyOn(dashboard, 'runMenuItemTracked')
    const router = createAppRouter(createMemoryHistory())
    const component = defineComponent({setup() { return useContextActions() }, template: '<div />'})
    const wrapper = mount(component, {global: {plugins: [router], provide: {[DASHBOARD]: dashboard}}})
    mounted.push(wrapper)
    wrapper.vm.select({id: 'restart', label: 'Restart', section: '', danger: false, view: 'restart-session'})
    expect(dashboard.state.actionNotice).toMatch(/container.*unavailable/i)
    expect(restart).not.toHaveBeenCalled()
})

it('reports unavailable file roots and disconnected commands', async () => {
    const dashboard = new Dashboard(() => ({start() {}, stop() {}, send() { return false }}))
    const router = createAppRouter(createMemoryHistory())
    const component = defineComponent({setup() { return useContextActions() }, template: '<div />'})
    const wrapper = mount(component, {global: {plugins: [router], provide: {[DASHBOARD]: dashboard}}})
    mounted.push(wrapper)
    wrapper.vm.select({id: 'files', label: 'Files', section: '', danger: false, view: 'files'}, 'box')
    expect(dashboard.state.actionNotice).toMatch(/files.*unavailable/i)
    dashboard.state.actionNotice = null
    wrapper.vm.select({id: 'command', label: 'Command', section: '', danger: false}, 'box')
    expect(dashboard.state.actionNotice).toMatch(/not connected/i)
})

it('reports a disabled context action without sending it', async () => {
    const dashboard = new Dashboard(() => ({start() {}, stop() {}, send() {}}))
    const send = vi.spyOn(dashboard, 'runMenuItem')
    const router = createAppRouter(createMemoryHistory())
    const component = defineComponent({setup() { return useContextActions() }, template: '<div />'})
    const wrapper = mount(component, {global: {plugins: [router], provide: {[DASHBOARD]: dashboard}}})
    mounted.push(wrapper)
    wrapper.vm.select({id: 'denied', label: 'Denied', section: '', danger: false, disabled: true, reason: 'Not permitted'})
    expect(dashboard.state.actionNotice).toBe('Not permitted')
    expect(send).not.toHaveBeenCalled()
})

describe.each(['card', 'repository'] as const)('%s context menu browser actions', surface => {
    it.each([
        ['unknown lock status', null, true],
        ['no configured lock', status('none'), true],
        ['login unavailable', status('unlocked'), false],
    ] as const)('omits Lock now with %s but keeps other browser actions', async (_label, lock, available) => {
        sessionLock.state.status = lock
        sessionLock.state.available = available
        await openGlobal(surface)
        expect(queryByRole(document.body, 'menuitem', {name: 'Lock now'})).toBeNull()
        expect(getByRole(document.body, 'menuitem', {name: /^Keyboard shortcuts/})).toBeTruthy()
        expect(getByRole(document.body, 'menuitem', {name: /^Help/})).toBeTruthy()
    })

    it('Help offers documentation and opens the shared keyboard shortcut reference after closing Help', async () => {
        const {user, dashboard} = await openGlobal(surface)
        const command = vi.spyOn(dashboard, 'runMenuItem')
        await user.click(getByRole(document.body, 'menuitem', {name: /^Help/}))
        await flushPromises()
        const help = getByRole(document.body, 'dialog', {name: 'Help'})
        const docs = getByRole(help, 'link', {name: 'Web dashboard documentation'})
        expect(docs.getAttribute('href')).toBe('https://jailbee.gisgro.io/docs/web-dashboard/')
        expect(docs.getAttribute('target')).toBe('_blank')
        await user.click(getByRole(help, 'button', {name: 'Keyboard shortcuts'}))
        await flushPromises()
        expect(queryByRole(document.body, 'dialog', {name: 'Help'})).toBeNull()
        expect(getByRole(document.body, 'dialog', {name: 'Keyboard shortcuts'})).toBeTruthy()
        expect(command).not.toHaveBeenCalled()
    })

    it('offers Lock now for a configured lock and invokes the session lock, not a server command', async () => {
        sessionLock.state.status = status('unlocked')
        const lockNow = vi.spyOn(sessionLock, 'lockNow').mockResolvedValue(null)
        const {user, dashboard} = await openGlobal(surface)
        const command = vi.spyOn(dashboard, 'runMenuItem')
        await user.click(getByRole(document.body, 'menuitem', {name: 'Lock now'}))
        await flushPromises()
        expect(lockNow).toHaveBeenCalledOnce()
        expect(command).not.toHaveBeenCalled()
    })
})

describe('Outbox and Mounts in the shared context tree', () => {
    async function openMenu(trigger: string) {
        const dashboard = new Dashboard(() => ({start() {}, stop() {}, send() {}}))
        seedContextMenus(dashboard)
        const item = (id: string, label: string, view: 'outbox' | 'mounts', hotkey: string) =>
            ({id, label, section: 'Configure', danger: false, view, hotkey})
        dashboard.state.repositoryMenus.alpha = repositoryMenuItems('alpha', [item('repo-outbox', 'Outbox (2)', 'outbox', 'o')])
        dashboard.state.actionMenus.box = containerMenuItems('box', 'alpha', [
            item('box-outbox', 'Outbox', 'outbox', 'o'), item('box-mounts', 'Mounts', 'mounts', 'm')])
        const router = createAppRouter(createMemoryHistory())
        await router.push('/')
        await router.isReady()
        const openMounts = vi.fn()
        const wrapper = mount(defineComponent({components: {RepoList}, setup: () => ({view}), template: '<RepoList :view="view" />'}),
            {attachTo: document.body, global: {plugins: [router], provide: {[DASHBOARD]: dashboard, 'open-mounts': openMounts}}})
        mounted.push(wrapper)
        const views = vi.spyOn(dashboard, 'actionView').mockReturnValue(() => {})
        const command = vi.spyOn(dashboard, 'runMenuItem')
        const user = userEvent.setup()
        await user.click(getByRole(document.body, 'button', {name: trigger}))
        await flushPromises()
        return {user, views, command, openMounts}
    }

    it.each([
        ['Actions for repository alpha', /^Outbox \(2\)/, 'outbox', 'alpha', 'Outbox'],
        ['Actions for box', /^Outbox/, 'outbox', 'box', 'Outbox'],
        ['Actions for box', /^Mounts/, 'mounts', 'box', 'Mounts — box'],
    ] as const)('%s %s opens its dialog for the scoped target, running no command', async (trigger, label, kind, name, title) => {
        const {user, views, command, openMounts} = await openMenu(trigger)
        await user.click(getByRole(document.body, 'menuitem', {name: label}))
        await flushPromises()
        if (kind === 'mounts') expect(openMounts).toHaveBeenCalledExactlyOnceWith(name)
        else {
            expect(getByRole(document.body, 'dialog', {name: title})).toBeTruthy()
            expect(views.mock.calls.some(call => call[0] === kind && call[1] === name)).toBe(true)
        }
        expect(command).not.toHaveBeenCalled()
    })
})


describe('container action surface scope', () => {
    it.each([false, true])('chooses the matching server tree, ancestors=%s', async includeAncestors => {
        const dashboard = new Dashboard(() => ({start() {}, stop() {}, send() {}}))
        dashboard.state.menuSections = [{path: 'Ancestors', label: '', icon: '', kind: 'group'}]
        dashboard.state.actionMenus = {box: [{id: 'full', label: 'Full context', section: '', danger: false}, {label: 'Repository', section: 'Ancestors', items: [{id: 'repo', label: 'Repo action', section: '', danger: false}]}]}
        const router = createAppRouter(createMemoryHistory())
        await router.push('/')
        await router.isReady()
        const wrapper = mount(ContainerActions, {attachTo: document.body, props: {name: 'box', includeAncestors}, global: {plugins: [router], provide: {[DASHBOARD]: dashboard}}})
        mounted.push(wrapper)
        await userEvent.setup().click(getByRole(document.body, 'button', {name: 'Actions for box'}))
        expect(getByRole(document.body, 'menuitem', {name: 'Full context'})).toBeTruthy()
        expect(!!queryByRole(document.body, 'menuitem', {name: 'Repository'})).toBe(includeAncestors)
    })
})
