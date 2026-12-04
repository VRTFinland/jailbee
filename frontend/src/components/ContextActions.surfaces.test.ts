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
import {reloadSettings} from '../settings'
import {sessionLock, type LockStatus} from '../sessionLock'
import {containerMenuItems, repositoryMenuItems, seedContextMenus} from '../test-data/contextMenus'
import RepoList from './RepoList.vue'
import ContainerActions from './ContainerActions.vue'
import {useContextActions} from '../composables/contextActions'

const mounted: ReturnType<typeof mount>[] = []
const view: FrontPageView = {seq: 1, gathered_at: '2026-12-03T12:00:00Z', columns: [], repos: [
    {prefix: 'alpha', containers: [{name: 'box', short_name: 'box', cells: ['box'], state: 'Running', agent: null,
        phase: null, depth: 0, orchestrator: false, child_count: 0, child: null}]},
]}
const status = (state: LockStatus['state']): LockStatus => ({state, idle_seconds: 600, forced: false, device_name: 'Browser'})

beforeEach(() => { reloadSettings(); sessionLock.reset() })
afterEach(() => {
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
        const wrapper = mount(defineComponent({components: {RepoList}, setup: () => ({view}), template: '<RepoList :view="view" />'}),
            {attachTo: document.body, global: {plugins: [router], provide: {[DASHBOARD]: dashboard}}})
        mounted.push(wrapper)
        const views = vi.spyOn(dashboard, 'actionView').mockReturnValue(() => {})
        const command = vi.spyOn(dashboard, 'runMenuItem')
        const user = userEvent.setup()
        await user.click(getByRole(document.body, 'button', {name: trigger}))
        await flushPromises()
        return {user, views, command}
    }

    it.each([
        ['Actions for repository alpha', /^Outbox \(2\)/, 'outbox', 'alpha', 'Outbox'],
        ['Actions for box', /^Outbox/, 'outbox', 'box', 'Outbox'],
        ['Actions for box', /^Mounts/, 'mounts', 'box', 'Mounts — box'],
    ] as const)('%s %s opens its dialog for the scoped target, running no command', async (trigger, label, kind, name, title) => {
        const {user, views, command} = await openMenu(trigger)
        await user.click(getByRole(document.body, 'menuitem', {name: label}))
        await flushPromises()
        expect(getByRole(document.body, 'dialog', {name: title})).toBeTruthy()
        expect(views.mock.calls.some(call => call[0] === kind && call[1] === name)).toBe(true)
        expect(command).not.toHaveBeenCalled()
    })
})


describe('container action surface scope', () => {
    it.each([false, true])('chooses the matching server tree, ancestors=%s', async includeAncestors => {
        const dashboard = new Dashboard(() => ({start() {}, stop() {}, send() {}}))
        dashboard.state.actionMenus = {box: [{id: 'full', label: 'Full context', section: '', danger: false}]}
        dashboard.state.cardActionMenus = {box: [{id: 'card', label: 'Card context', section: '', danger: false}]}
        const router = createAppRouter(createMemoryHistory())
        await router.push('/')
        await router.isReady()
        const wrapper = mount(ContainerActions, {attachTo: document.body, props: {name: 'box', includeAncestors}, global: {plugins: [router], provide: {[DASHBOARD]: dashboard}}})
        mounted.push(wrapper)
        await userEvent.setup().click(getByRole(document.body, 'button', {name: 'Actions for box'}))
        expect(getByRole(document.body, 'menuitem', {name: includeAncestors ? 'Full context' : 'Card context'})).toBeTruthy()
        expect(queryByRole(document.body, 'menuitem', {name: includeAncestors ? 'Card context' : 'Full context'})).toBeNull()
    })
})
