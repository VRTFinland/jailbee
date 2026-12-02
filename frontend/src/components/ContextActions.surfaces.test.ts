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
import {seedContextMenus} from '../test-data/contextMenus'
import RepoList from './RepoList.vue'

const mounted: ReturnType<typeof mount>[] = []
const view: FrontPageView = {seq: 1, gathered_at: '2026-12-03T12:00:00Z', columns: [], repos: [
    {prefix: 'alpha', containers: [{name: 'box', cells: ['box'], state: 'Running', agent: null,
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
