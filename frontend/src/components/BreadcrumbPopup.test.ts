import {mount, flushPromises, config} from '@vue/test-utils'
import {afterEach, describe, expect, it, vi} from 'vitest'
import {createMemoryHistory, createRouter} from 'vue-router'
import {getByRole, getAllByRole} from '@testing-library/dom'
import userEvent from '@testing-library/user-event'
import BreadcrumbPopup from './BreadcrumbPopup.vue'
import {ICON_PATHS} from './ui/material-symbols/paths'
import samples from '../test-data/protocol-samples.json'
import type {ActionMenuEntry, ContainerRow, FrontPageView, MenuSection} from '../protocol'
import {Dashboard, DASHBOARD} from '../dashboard'
import {updateSettings} from '../settings'

config.global.stubs.DialogPortal = {template: '<slot />'}
const wrappers: ReturnType<typeof mount>[] = []
afterEach(() => { wrappers.splice(0).forEach(wrapper => wrapper.unmount()); vi.unstubAllGlobals() })
const view = samples.front_pages.agent_sessions as FrontPageView
const repo = view.repos[0]!
const row = {...repo.containers[0]!, new_session: {effective: 'claude', agents: ['claude-jb'], resumable: []}}
const own: ActionMenuEntry[] = [{id: 'own', label: 'Own action', section: '', danger: false}]

async function popup(level: 'global' | 'repository' | 'container' | 'session', at = '/') {
    const router = createRouter({history: createMemoryHistory(), routes: [
        {path: '/', name: 'front', component: {template: '<div />'}},
        {path: '/repos/:prefix', name: 'repo', component: {template: '<div />'}},
        {path: '/containers/:name', name: 'container', component: {template: '<div />'}},
        {path: '/files/:name/:path(.*)*', name: 'container-files', component: {template: '<div />'}},
        {path: '/repos/:prefix/sessions/:agent/:sessionId', name: 'session', component: {template: '<div />'}},
    ]})
    await router.push(at)
    const dashboard = new Dashboard(() => ({start() {}, stop() {}, send() {}}))
    dashboard.state.connected = true
    const run = vi.spyOn(dashboard, 'runMenuItem')
    const sibling = repo.containers[1]!
    dashboard.state.actionMenus[sibling.name] = [{id: 'sibling-action', label: 'Sibling action', section: '', danger: false}]
    const repos = [repo, {...repo, prefix: 'other', containers: []}]
    const openMounts = vi.fn()
    const wrapper = mount(BreadcrumbPopup, {attachTo: document.body, props: {
        level, label: 'Switch', repos, repo, row, session: {agent: 'claude', id: 'current'}, items: own,
    }, slots: {default: '<button>Switch</button>'}, global: {plugins: [router], provide: {[DASHBOARD]: dashboard, 'open-mounts': openMounts}}})
    wrappers.push(wrapper)
    const user = userEvent.setup()
    await user.click(getByRole(wrapper.element, 'button', {name: 'Switch'}))
    return {wrapper, router, user, run, dashboard, openMounts, dialog: getByRole(document.body, 'dialog', {name: 'Switch'})}
}

describe('breadcrumb sibling switcher', () => {
    it('runs the current action when the menus are refreshed under its open submenu', async () => {
        const {dialog, user, run, wrapper} = await popup('repository')
        await user.click(getByRole(dialog, 'button', {name: 'Actions'}))
        await wrapper.setProps({items: [{...own[0]!, id: 'own-refreshed'} as ActionMenuEntry]})
        await user.click(getByRole(document.body, 'button', {name: 'Own action'}))
        expect(run).toHaveBeenCalledExactlyOnceWith('own-refreshed')
    })
    it('offers the container new-session choices in the session menu', async () => {
        vi.stubGlobal('fetch', vi.fn(async () => new Response(JSON.stringify({container: row.name, repo: repo.prefix, sessions: [], new_session: {effective: 'claude', agents: ['claude-jb'], resumable: []}}), {status: 200})))
        const {dialog} = await popup('session')
        await flushPromises()
        expect(getByRole(dialog, 'button', {name: 'New session (claude)'})).toBeTruthy()
        expect(getByRole(dialog, 'button', {name: 'New session with claude-jb'})).toBeTruthy()
    })
    it.each([[true, 'No live sessions'], [false, 'Sessions unknown']])('words an empty session list by whether the agents were read: %s', async (known, words) => {
        vi.stubGlobal('fetch', vi.fn(() => new Promise(() => {})))
        const {dialog, wrapper} = await popup('session')
        await wrapper.setProps({session: null, row: {...row, card: {...row.card!, sessions: [], sessions_known: known}}})
        expect(dialog.textContent).toContain(words)
        expect(dialog.textContent!.includes('No live sessions')).toBe(known)
    })
    it('shows icons immediately and retains options on row refresh', async () => {
        vi.stubGlobal('fetch', vi.fn(() => new Promise(() => {})))
        const {dialog, wrapper} = await popup('session')
        for (const name of ['New session (claude)', 'New session with claude-jb']) {
            expect(getByRole(dialog, 'button', {name}).querySelector('svg path')?.getAttribute('d')).toBe(ICON_PATHS.add)
        }
        await wrapper.setProps({row: {...row, new_session: {...row.new_session, agents: ['codex']}}})
        expect(getByRole(dialog, 'button', {name: 'New session (claude)'})).toBeTruthy()
        expect(getByRole(dialog, 'button', {name: 'New session with codex'})).toBeTruthy()
    })
    it('closes the new-session rows with the reason while the state is not current', async () => {
        vi.stubGlobal('fetch', vi.fn(() => new Promise(() => {})))
        const {dialog, dashboard} = await popup('session')
        const rows = () => ['New session (claude)', 'New session with claude-jb'].map(name => getByRole<HTMLButtonElement>(dialog, 'button', {name}))
        expect(rows().map(row => [row.disabled, row.title])).toEqual([[false, ''], [false, '']])
        dashboard.state.connected = false
        await flushPromises()
        expect(rows().map(row => [row.disabled, row.title])).toEqual(Array(2).fill([true, 'Unavailable: not connected to the server']))
    })
    it('starts another agent and navigates to its new session', async () => {
        let reads = 0
        vi.stubGlobal('fetch', vi.fn(async () => new Response(JSON.stringify({container: row.name, repo: repo.prefix, sessions: ++reads >= 2 ? [{agent: 'claude', session_id: 'new-id', live: true}] : [], new_session: {effective: 'claude', agents: ['claude-jb'], resumable: []}}), {status: 200})))
        const {dialog, user, dashboard, router} = await popup('session')
        const start = vi.spyOn(dashboard, 'openAgentSession').mockResolvedValue({entryId: 7})
        await flushPromises()
        await user.click(getByRole(dialog, 'button', {name: 'New session with claude-jb'}))
        await flushPromises()
        expect(start).toHaveBeenCalledWith(row.name, 'claude-jb', null)
        await vi.waitFor(() => expect(router.currentRoute.value.path).toBe(`/repos/${repo.prefix}/sessions/claude/new-id`), {timeout: 3000})
    })
    it('reports a refused start without navigating', async () => {
        vi.stubGlobal('fetch', vi.fn(async () => new Response(JSON.stringify({container: row.name, repo: repo.prefix, sessions: [], new_session: {effective: 'claude', agents: [], resumable: []}}), {status: 200})))
        const {dialog, user, dashboard, router} = await popup('session')
        vi.spyOn(dashboard, 'openAgentSession').mockResolvedValue({reason: 'Not allowed'})
        await flushPromises()
        await user.click(getByRole(dialog, 'button', {name: 'New session (claude)'}))
        await flushPromises()
        expect(dashboard.state.actionNotice).toBe('Not allowed')
        expect(router.currentRoute.value.path).toBe('/')
    })
    it('opens a container submenu from the non-interactive card body', async () => {
        const {dialog, user, dashboard} = await popup('container')
        dashboard.state.actionMenus[row.name] = own
        const card = getByRole(dialog, 'button', {name: row.cells[0]}).closest('li')!
        await user.click(card)
        expect(getByRole(dialog, 'button', {name: 'Own action'})).toBeTruthy()
    })
    it('dispatches a root action at root scope while a container flyout is open', async () => {
        vi.stubGlobal('matchMedia', (media: string) => ({media, matches: media.includes('pointer: fine') && media.includes('min-width'), addEventListener() {}, removeEventListener() {}}))
        const {dialog, user, run} = await popup('global')
        await user.click(getByRole(dialog, 'button', {name: repo.prefix}))
        const repository = getByRole(dialog, 'group', {name: repo.prefix})
        const card = repository.querySelector(`[data-container="${row.name}"]`) as HTMLElement
        await user.click(getByRole(card, 'button', {name: row.cells[0]}))
        expect(getByRole(dialog, 'group', {name: row.short_name})).toBeTruthy()
        await user.click(getByRole(dialog, 'button', {name: 'Own action'}))
        expect(run).toHaveBeenCalledWith('own')
    })
    it('opens a repository beside the logo popup and restores its row with Escape', async () => {
        vi.stubGlobal('matchMedia', (media: string) => ({media, matches: media.includes('pointer: fine') && media.includes('min-width'), addEventListener() {}, removeEventListener() {}}))
        const {dialog, user} = await popup('global')
        const trigger = getByRole(dialog, 'button', {name: repo.prefix})
        trigger.focus()
        await user.keyboard('{ArrowRight}')
        const child = getByRole(dialog, 'group', {name: repo.prefix})
        expect(getByRole(dialog, 'link', {name: 'Dashboard'})).toBeTruthy()
        expect(document.activeElement).toBe(getByRole(child, 'link', {name: 'Open repository view'}))
        await user.keyboard('{Escape}')
        expect(child.isConnected).toBe(false)
        expect(document.activeElement).toBe(trigger)
    })
    it.each(['files', 'sessions'] as const)('opens the actual %s view with its chip hotkey', async view => {
        const {wrapper, dialog, router, dashboard, run} = await popup('container')
        dashboard.state.fileRoots = [{name: row.name, path: '/workspace', state: 'Running'}]
        await wrapper.setProps({items: [{id: 'quick', label: view === 'files' ? 'Files' : 'Sessions', view, hotkey: 'F', section: 'Quick', danger: false}], sections: [{path: 'Quick', label: '', icon: 'files', kind: 'group'}]})
        dialog.dispatchEvent(new KeyboardEvent('keydown', {key: 'F', bubbles: true, cancelable: true}))
        await flushPromises()
        expect(router.currentRoute.value.name).toBe(view === 'files' ? 'container-files' : 'container')
        expect(router.currentRoute.value.params.name).toBe(row.name)
        if (view === 'files') expect(router.currentRoute.value.params.path).toEqual(['workspace'])
        expect(run).not.toHaveBeenCalled()
        expect(dialog.isConnected).toBe(false)
    })
    it('keeps unavailable repository actions reachable by arrow keys with an accessible reason', async () => {
        const {wrapper, dialog, user, run} = await popup('repository')
        await wrapper.setProps({items: [{id: 'blocked', label: 'Refused', hotkey: 'x', disabled: true, reason: 'Not permitted', section: '', danger: false}]})
        await user.click(getByRole(dialog, 'button', {name: 'Actions'}))
        const refused = getByRole(dialog, 'button', {name: 'Refused'})
        expect(document.activeElement).toBe(refused)
        expect(document.getElementById(refused.getAttribute('aria-describedby')!)?.textContent).toBe('Not permitted')
        await user.keyboard('{Enter}')
        expect(run).not.toHaveBeenCalled()
        expect(dialog.isConnected).toBe(true)
    })
    it('does not consume disabled hotkeys, modifiers or typing in fields', async () => {
        const {wrapper, dialog, run} = await popup('container')
        await wrapper.setProps({items: [{id: 'blocked', label: 'Refused', hotkey: 'x', disabled: true, section: '', danger: false}, {id: 'run', label: 'Run', hotkey: 'r', section: '', danger: false}]})
        for (const options of [{key: 'x'}, {key: 'r', ctrlKey: true}, {key: 'r', metaKey: true}, {key: 'r', altKey: true}]) {
            const event = new KeyboardEvent('keydown', {...options, bubbles: true, cancelable: true})
            dialog.dispatchEvent(event)
            expect(event.defaultPrevented).toBe(false)
        }
        for (const tag of ['input', 'textarea', 'select', 'div']) {
            const field = document.createElement(tag)
            if (tag === 'div') field.setAttribute('contenteditable', 'true')
            dialog.append(field)
            const event = new KeyboardEvent('keydown', {key: 'r', bubbles: true, cancelable: true})
            field.dispatchEvent(event)
            expect(event.defaultPrevented).toBe(false)
            field.remove()
        }
        expect(run).not.toHaveBeenCalled()
        expect(dialog.isConnected).toBe(true)
    })
    it.each(['global'] as const)('%s lists only repositories in the supplied order and marks the current repository', async level => {
        const {dialog, user, router} = await popup(level)
        const home = getByRole(dialog, 'link', {name: 'Dashboard'})
        expect(home.getAttribute('aria-current')).toBe('true')
        expect(getByRole(dialog, 'heading', {name: 'Repositories'})).toBeTruthy()
        const buttons = getAllByRole(dialog, 'button').filter(button => button.hasAttribute('data-submenu'))
        expect(buttons.map(button => button.textContent?.trim())).toEqual([repo.prefix, 'other'])
        expect(buttons[0]!.getAttribute('aria-current')).toBe('true')
        expect(Array.from(dialog.querySelectorAll('a[href], button, [role="heading"]')).map(row => row.textContent?.trim())).toEqual(['Dashboard', 'Own action', 'Repositories', repo.prefix, 'other'])
        await user.click(buttons[1]!)
        await user.click(getByRole(dialog, 'link', {name: 'Open repository view'}))
        await flushPromises()
        expect(router.currentRoute.value.path).toBe('/repos/other')
        expect(document.querySelector('[role="dialog"]')).toBeNull()
    })
    it.each([`/repos/${repo.prefix}`, `/containers/${row.name}`])('logo at %s offers Dashboard and global actions without repositories', async at => {
        const {dialog} = await popup('global', at)
        expect(Array.from(dialog.querySelectorAll('a[href], button, [role="heading"]')).map(row => row.textContent?.trim())).toEqual(['Dashboard', 'Own action'])
        expect(getByRole(dialog, 'link', {name: 'Dashboard'}).hasAttribute('aria-current')).toBe(false)
        expect(dialog.textContent).not.toContain('No repositories')
        expect(dialog.textContent).not.toContain('No live sessions')
    })
    it('lists repositories in the logo off the front page when asked to', async () => {
        const {wrapper, dialog} = await popup('global', `/repos/${repo.prefix}`)
        await wrapper.setProps({listRepositories: true})
        expect(getAllByRole(dialog, 'button').filter(button => button.hasAttribute('data-submenu')).map(button => button.textContent?.trim())).toEqual([repo.prefix, 'other'])
    })
    it('lists more than three repositories in the logo without a More row', async () => {
        const {wrapper, dialog} = await popup('global')
        await wrapper.setProps({repos: ['delta', 'alpha', repo.prefix, 'beta', 'gamma'].map(prefix => ({...repo, prefix}))})
        const destinations = getAllByRole(dialog, 'button').filter(button => ['delta', 'alpha', repo.prefix, 'beta', 'gamma'].includes(button.textContent?.trim() ?? ''))
        expect(destinations.map(button => button.textContent?.trim())).toEqual(['delta', 'alpha', repo.prefix, 'beta', 'gamma'])
        expect(getByRole(dialog, 'button', {name: repo.prefix}).getAttribute('aria-current')).toBe('true')
        expect(dialog.textContent).not.toContain('More')
    })
    it('lists the current repository marked current even when it is the only one', async () => {
        const {wrapper, dialog} = await popup('repository')
        await wrapper.setProps({repos: [repo]})
        expect(getByRole(dialog, 'heading', {name: 'Repositories'}).hasAttribute('data-section-start')).toBe(true)
        expect(getByRole(dialog, 'button', {name: repo.prefix}).getAttribute('aria-current')).toBe('true')
        expect(dialog.textContent).not.toContain('No repositories')
    })
    it('lists the repository view, the Actions submenu and every repository in the supplied order', async () => {
        const {wrapper, dialog} = await popup('repository')
        await wrapper.setProps({repos: ['a', 'b', repo.prefix, 'c'].map(prefix => ({...repo, prefix}))})
        expect(Array.from(dialog.querySelectorAll('a[href], button, [role="heading"]')).map(row => row.textContent?.trim()))
            .toEqual(['Open repository view', 'Actions', 'Repositories', 'a', 'b', repo.prefix, 'c'])
        const buttons = getAllByRole(dialog, 'button').filter(button => button.dataset.submenu !== 'Actions' && button.hasAttribute('data-submenu'))
        expect(buttons.filter(button => button.getAttribute('aria-current') === 'true').map(button => button.textContent?.trim())).toEqual([repo.prefix])
        expect(dialog.textContent).not.toContain('Own action')
        expect(dialog.textContent).not.toContain('More')
    })
    it('opens the current repository row as its container cards', async () => {
        const {dialog, user} = await popup('repository')
        await user.click(getByRole(dialog, 'button', {name: repo.prefix}))
        expect(Array.from(dialog.querySelectorAll('[data-container]')).map(card => card.getAttribute('data-container'))).toEqual(repo.containers.map(container => container.name))
    })
    it('omits the Actions row when the repository has no actions', async () => {
        const {wrapper, dialog} = await popup('repository')
        await wrapper.setProps({items: []})
        expect(dialog.querySelector('[data-submenu="Actions"]')).toBeNull()
        expect(getByRole(dialog, 'heading', {name: 'Repositories'})).toBeTruthy()
    })
    it('orders repository cards by most recent session without changing the supplied order', async () => {
        const {wrapper, dialog, user} = await popup('global')
        const base = structuredClone(repo.containers[0]!)
        const make = (name: string, ages: (number | null)[]) => ({...structuredClone(base), name, card: {...base.card!, sessions: ages.map(age => ({...base.card!.sessions[0]!, activity_age_seconds: age}))}})
        const containers = [make('old', [800]), make('unknown', [null]), make('recent', [500, 10]), make('unknown-two', [])]
        const source = {...repo, containers}
        await wrapper.setProps({repos: [source]})
        const origin = getByRole(dialog, 'button', {name: repo.prefix})
        expect(origin.querySelector('.ui-menu-chevron svg')).not.toBeNull()
        await user.click(origin)
        expect(Array.from(dialog.querySelectorAll('[data-container]')).map(card => card.getAttribute('data-container'))).toEqual(['recent', 'old', 'unknown', 'unknown-two'])
        expect(containers.map(container => container.name)).toEqual(['old', 'unknown', 'recent', 'unknown-two'])
    })
    it('orders the sibling cards by the Menu order setting', async () => {
        const {wrapper, dialog, dashboard} = await popup('container')
        const make = (name: string, age: number) => ({...structuredClone(row), name, short_name: name, card: {...row.card!, sessions: [{...row.card!.sessions[0]!, activity_age_seconds: age}]}})
        await wrapper.setProps({repo: {...repo, containers: [make('c-used', 600), row, make('a-quiet', 900), make('b-busy', 1)]}})
        dashboard.state.view = {...view, recent_containers: {[repo.prefix]: ['c-used', row.name]}}
        const siblings = () => Array.from(dialog.querySelectorAll('[data-container]')).map(card => card.getAttribute('data-container')).filter(name => name !== row.name)
        try {
            await flushPromises()
            expect(siblings()).toEqual(['c-used', 'b-busy', 'a-quiet'])
            updateSettings({menuOrder: 'activity'})
            await flushPromises()
            expect(siblings()).toEqual(['b-busy', 'c-used', 'a-quiet'])
            updateSettings({menuOrder: 'name'})
            await flushPromises()
            expect(siblings()).toEqual(['a-quiet', 'b-busy', 'c-used'])
        } finally {
            updateSettings({menuOrder: 'recent'})
        }
    })
    it('opens repository and card submenus only on click, not mouse hover', async () => {
        vi.stubGlobal('matchMedia', (media: string) => ({media, matches: media.includes('pointer: fine') && media.includes('min-width'), addEventListener() {}, removeEventListener() {}}))
        const {dialog, user} = await popup('global')
        const origin = getByRole(dialog, 'button', {name: repo.prefix})
        await user.hover(origin)
        await new Promise(resolve => setTimeout(resolve, 300))
        expect(dialog.querySelector('[role="group"]')).toBeNull()
        await user.click(origin)
        const group = getByRole(dialog, 'group', {name: repo.prefix})
        const sibling = repo.containers[1]!
        const card = group.querySelector(`[data-container="${sibling.name}"]`) as HTMLElement
        const trigger = getByRole(card, 'button', {name: sibling.cells[0]})
        await user.hover(trigger)
        await new Promise(resolve => setTimeout(resolve, 300))
        expect(getByRole(dialog, 'group', {name: repo.prefix})).toBeTruthy()
        expect(dialog.querySelector(`[role="group"][aria-label="${sibling.short_name}"]`)).toBeNull()
        await user.click(trigger)
        expect(getByRole(dialog, 'link', {name: sibling.cells[0]})).toBeTruthy()
    })
    it('opens a repository submenu with its container cards and returns to the list', async () => {
        const {dialog, user} = await popup('global')
        const origin = getByRole(dialog, 'button', {name: repo.prefix})
        await user.click(origin)
        expect(document.activeElement).toBe(getByRole(dialog, 'link', {name: 'Open repository view'}))
        expect(Array.from(dialog.querySelectorAll('[data-container]')).map(card => card.getAttribute('data-container'))).toEqual(repo.containers.map(container => container.name))
        await user.click(getByRole(dialog, 'button', {name: 'Back'}))
        expect(document.activeElement).toBe(getByRole(dialog, 'button', {name: repo.prefix}))
        await user.click(getByRole(dialog, 'button', {name: repo.prefix}))
        await user.keyboard('{Escape}')
        expect(document.activeElement).toBe(getByRole(dialog, 'button', {name: repo.prefix}))
    })
    it('returns to the list when the selected repository disappears', async () => {
        const {wrapper, dialog, user} = await popup('global')
        await user.click(getByRole(dialog, 'button', {name: 'other'}))
        await wrapper.setProps({repos: [repo]})
        await flushPromises()
        expect(getByRole(dialog, 'button', {name: repo.prefix})).toBeTruthy()
        expect(dialog.querySelector('[data-back]')).toBeNull()
        expect(document.activeElement).toBe(getByRole(dialog, 'link', {name: 'Dashboard'}))
    })
    it('refreshes cards from a new snapshot while the repository submenu stays open', async () => {
        const {wrapper, dialog, user} = await popup('global')
        await user.click(getByRole(dialog, 'button', {name: repo.prefix}))
        const changed = {...repo, containers: [{...row, name: 'fresh-container', short_name: 'fresh-container'}]}
        await wrapper.setProps({repos: [changed]})
        expect(Array.from(dialog.querySelectorAll('[data-container]')).map(card => card.getAttribute('data-container'))).toEqual(['fresh-container'])
        expect(getByRole(dialog, 'button', {name: 'Back'})).toBeTruthy()
    })
    it('keeps a repository card menu open until its action executes', async () => {
        const {dialog, user, run} = await popup('global')
        await user.click(getByRole(dialog, 'button', {name: repo.prefix}))
        const sibling = repo.containers[1]!
        const card = dialog.querySelector(`[data-container="${sibling.name}"]`) as HTMLElement
        await user.click(getByRole(card, 'button', {name: sibling.cells[0]}))
        expect(dialog.isConnected).toBe(true)
        await user.click(getByRole(dialog, 'button', {name: 'Sibling action'}))
        expect(run).toHaveBeenCalledWith('sibling-action')
        expect(dialog.isConnected).toBe(false)
    })
    it('explains an unavailable new-container action without dispatching it', async () => {
        const {dialog, user, dashboard, run} = await popup('global')
        dashboard.state.repositoryMenus.other = [{id: 'other-new', label: 'New container…', section: '', danger: false, context: 'repository', target: 'repo:other', disabled: true, reason: 'Quota exhausted'}]
        await user.click(getByRole(dialog, 'button', {name: 'other'}))
        const action = getByRole(dialog, 'button', {name: 'New container…'})
        expect(action.getAttribute('aria-disabled')).toBe('true')
        expect(document.getElementById(action.getAttribute('aria-describedby')!)?.textContent).toBe('Quota exhausted')
        await user.click(action)
        await user.keyboard('{Enter}')
        expect(run).not.toHaveBeenCalled()
        expect(dialog.isConnected).toBe(true)
    })
    it('opens the selected repository form even for an empty repository', async () => {
        const {dialog, user, dashboard, run} = await popup('global')
        vi.stubGlobal('fetch', vi.fn(async () => Response.json({default_branch: 'main', branches: ['main']})))
        dashboard.state.repositoryMenus.other = [{id: 'other-new', label: 'New container…', section: '', danger: false, context: 'repository', target: 'repo:other'}]
        await user.click(getByRole(dialog, 'button', {name: 'other'}))
        expect(getByRole(dialog, 'link', {name: 'Open repository view'}).getAttribute('href')).toBe('/repos/other')
        await user.click(getByRole(dialog, 'button', {name: 'New container…'}))
        expect(getByRole(document.body, 'dialog', {name: 'New container'}).textContent).toContain('Repository: other')
        expect(fetch).toHaveBeenCalledWith('/api/repos/other/new-container', expect.anything())
        expect(run).not.toHaveBeenCalled()
        expect(dialog.isConnected).toBe(false)
    })
    it('puts the container view and its card before compact sibling cards, without action rows', async () => {
        const {dialog, dashboard} = await popup('container')
        dashboard.state.actionMenus[row.name] = own
        await flushPromises()
        expect(getByRole(dialog, 'link', {name: 'Open container view'}).getAttribute('href')).toBe(`/containers/${row.name}`)
        const heading = getByRole(dialog, 'heading', {name: 'Other containers'})
        expect(heading.classList.contains('ui-menu-row-heading')).toBe(true)
        expect(heading.hasAttribute('data-section-start')).toBe(true)
        const open = getByRole(dialog, 'link', {name: 'Open container view'})
        const current = dialog.querySelector(`[data-container="${row.name}"]`)!
        const sibling = dialog.querySelector(`[data-container="${repo.containers[1]!.name}"]`)!
        for (const [first, second] of [[open, current], [current, heading], [heading, sibling]]) {
            expect(first!.compareDocumentPosition(second!) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy()
        }
        // The card's own ⋮ menu holds the container's actions.
        expect(dialog.querySelectorAll('.menu-row')).toHaveLength(0)
        expect(dialog.querySelectorAll('[data-hotkey]')).toHaveLength(0)
        expect(current.querySelector('[aria-current="true"]')).not.toBeNull()
        expect(getByRole(current as HTMLElement, 'button', {name: row.cells[0]})).toBeTruthy()
        expect(Array.from(dialog.querySelectorAll('[data-container]')).map(card => card.getAttribute('data-container')))
            .toEqual([row.name, ...repo.containers.slice(1).map(container => container.name)])
    })
    it('groups the current orchestrator’s children and a child’s orchestrator without duplicates', async () => {
        const {wrapper, dialog} = await popup('container')
        const make = (name: string, parent: string | null, state = 'Running', orchestrator = false) => ({
            ...structuredClone(row), name, short_name: name, state, orchestrator,
            child: parent ? {orchestrator: parent, orchestrator_short_name: parent, state: 'working', runner: null} : null,
        })
        const parent = make('parent', null, 'Running', true)
        const running = make('running', 'parent')
        const stopped = make('stopped', 'parent', 'Stopped')
        const other = make('other', null)
        const nested = make('nested', 'running')
        const family = {...repo, containers: [parent, running, stopped, other, nested]}
        updateSettings({menuOrder: 'name'})
        try {
            await wrapper.setProps({repo: family, row: parent})
            const sequence = () => Array.from(dialog.querySelectorAll('[data-container], [role="heading"]')).map(el => el.getAttribute('data-container') ?? el.textContent?.trim())
            expect(sequence()).toEqual(['parent', 'Child containers', 'running', 'stopped', 'Other containers', 'nested', 'other'])
            expect(dialog.querySelector('[data-container="stopped"]')?.getAttribute('data-state')).toBe('Stopped')
            await wrapper.setProps({row: running})
            expect(sequence()).toEqual(['running', 'Orchestrator', 'parent', 'Other containers', 'nested', 'other', 'stopped'])
            await wrapper.setProps({row: other})
            expect(sequence()).toEqual(['other', 'Other containers', 'nested', 'parent', 'running', 'stopped'])
            await wrapper.setProps({repo: {...family, containers: [running, stopped]}, row: running})
            expect(sequence()).toEqual(['running', 'Other containers', 'stopped'])
        } finally {
            updateSettings({menuOrder: 'recent'})
        }
    })
    it('omits the Other containers heading when the current container has no siblings', async () => {
        const {wrapper, dialog} = await popup('container')
        await wrapper.setProps({repo: {...repo, containers: [row]}})
        expect(dialog.textContent).not.toContain('Other containers')
        expect(getByRole(dialog, 'link', {name: 'Open container view'})).toBeTruthy()
    })
    it('marks the current card and opens a sibling flyout with keyboard focus restored', async () => {
        vi.stubGlobal('matchMedia', (media: string) => ({media, matches: media.includes('pointer: fine') && media.includes('min-width'), addEventListener() {}, removeEventListener() {}}))
        const {dialog, user} = await popup('container')
        const current = dialog.querySelector(`[data-container="${row.name}"]`) as HTMLElement
        expect(getByRole(current, 'button', {name: row.cells[0]}).getAttribute('aria-current')).toBe('true')
        expect(current.textContent).toContain('this container')
        const sibling = repo.containers[1]!
        const card = dialog.querySelector(`[data-container="${sibling.name}"]`) as HTMLElement
        const trigger = getByRole(card, 'button', {name: sibling.cells[0]})
        expect(card.querySelector('[aria-label^="Actions for"]')).toBeNull()
        trigger.focus()
        await user.keyboard('{ArrowRight}')
        const flyout = getByRole(dialog, 'group', {name: sibling.short_name})
        expect(document.activeElement).toBe(getByRole(flyout, 'button', {name: 'Sibling action'}))
        expect(trigger.getAttribute('aria-expanded')).toBe('true')
        await user.keyboard('{Escape}')
        expect(document.activeElement).toBe(trigger)
    })
    it('opens a sibling card as a submenu with its navigation and actions', async () => {
        const {dialog, user, run} = await popup('container')
        const sibling = repo.containers[1]!
        const card = dialog.querySelector(`[data-container="${sibling.name}"]`) as HTMLElement
        await user.click(getByRole(card, 'button', {name: sibling.cells[0]}))
        expect(getByRole(dialog, 'link', {name: sibling.cells[0]})).toBeTruthy()
        await user.click(getByRole(dialog, 'button', {name: 'Sibling action'}))
        expect(run).toHaveBeenCalledWith('sibling-action')
    })
    it('draws a container as one submenu row without independent links or controls', async () => {
        const {wrapper, dialog} = await popup('container')
        const sibling = repo.containers[1]!
        const orchestrator = {...sibling, orchestrator: true, card: {...row.card!, pr: {number: 42, state: 'open' as const, slug: 'example/widgets'}}}
        await wrapper.setProps({repo: {...repo, containers: [row, orchestrator]}})
        const item = dialog.querySelector(`[data-container="${sibling.name}"]`) as HTMLElement
        expect(item.querySelectorAll('a, button, [tabindex]')).toHaveLength(1)
        expect(getByRole(item, 'button', {name: sibling.short_name}).getAttribute('data-submenu')).toBe(sibling.name)
    })
    it('opens the pinned card\'s resource history and closes the breadcrumb', async () => {
        const {dialog, user, router} = await popup('container')
        await user.click(getByRole(dialog.querySelector(`[data-container="${row.name}"]`)!, 'button', {name: row.short_name}))
        await user.click(dialog.querySelector('.ui-menu-card-header [data-resource-action="cpu"]')!)
        await flushPromises()
        expect(dialog.isConnected).toBe(false)
        expect(router.currentRoute.value.fullPath).toBe(`/containers/${row.name}?section=activity`)
    })
    it('opens a sibling card menu without closing the popup and executes its action', async () => {
        const {dialog, user, run} = await popup('container')
        const sibling = repo.containers[1]!
        const card = dialog.querySelector(`[data-container="${sibling.name}"]`) as HTMLElement
        expect(getByRole(card, 'button', {name: sibling.cells[0]})).toBeTruthy()
        await user.click(getByRole(card, 'button', {name: sibling.cells[0]}))
        expect(dialog.isConnected).toBe(true)
        await user.click(getByRole(dialog, 'button', {name: 'Sibling action'}))
        expect(run).toHaveBeenCalledWith('sibling-action')
        expect(dialog.isConnected).toBe(false)
    })
    it.each(['mounts', 'outbox'] as const)('keeps a sibling %s dialog mounted after closing the popup', async kind => {
        const {dialog, user, dashboard, run, openMounts} = await popup('container')
        const sibling = repo.containers[1]!
        const views = vi.spyOn(dashboard, 'actionView').mockReturnValue(() => {})
        dashboard.state.actionMenus[sibling.name] = [{id: kind, label: kind, view: kind, section: '', danger: false}]
        const card = dialog.querySelector(`[data-container="${sibling.name}"]`) as HTMLElement
        await user.click(getByRole(card, 'button', {name: sibling.cells[0]}))
        await user.click(getByRole(dialog, 'button', {name: kind}))
        await flushPromises()
        expect(dialog.isConnected).toBe(false)
        if (kind === 'mounts') expect(openMounts).toHaveBeenCalledExactlyOnceWith(sibling.name)
        else {
            expect(getByRole(document.body, 'dialog', {name: /^Outbox/})).toBeTruthy()
            expect(views.mock.calls.some(call => call[0] === kind && call[1] === sibling.name)).toBe(true)
        }
        expect(run).not.toHaveBeenCalled()
    })
    it.each(['mounts', 'egress'] as const)('keeps %s open after a card part closes the breadcrumb', async kind => {
        const {wrapper, dialog, user, dashboard, openMounts} = await popup('container')
        const sibling = repo.containers[1]!
        const views = vi.spyOn(dashboard, 'actionView').mockReturnValue(() => {})
        dashboard.state.actionsDisabled = false
        dashboard.state.actionMenus[sibling.name] = [{id: kind, label: kind, view: kind, section: '', danger: false}]
        dashboard.state.cardActions[sibling.name] = [{id: kind, label: kind, view: kind, section: '', danger: false, quick: kind}]
        const updated: ContainerRow = {...sibling, card: {...row.card!, exceptions: {loose: false, loose_seconds_left: null, egress: ['docs.example.test'], mounts: [{kind: 'docs', letter: 'D', attached: true, configured: true, level: 'hour', seconds_left: 100}]}}}
        const updatedRepo = {...repo, containers: [row, updated]}
        await wrapper.setProps({repo: updatedRepo, repos: [updatedRepo]})
        await user.click(getByRole(dialog, 'button', {name: sibling.cells[0]}))
        if (kind === 'mounts') {
            await user.click(getByRole(document.body, 'button', {name: '1 of 1 optional mounts attached'}))
            await user.click(getByRole(document.body, 'button', {name: 'All mount details'}))
        } else await user.click(getByRole(document.body, 'button', {name: '1 extra egress entry'}))
        await flushPromises()
        expect(dialog.isConnected).toBe(false)
        if (kind === 'mounts') expect(openMounts).toHaveBeenCalledExactlyOnceWith(sibling.name)
        else {
            expect(getByRole(document.body, 'dialog', {name: /^Egress/})).toBeTruthy()
            expect(views.mock.calls.some(call => call[0] === kind && call[1] === sibling.name)).toBe(true)
        }
    })
    const sectioned: ActionMenuEntry[] = [
        {id: 'new', label: 'New container…', hotkey: 'n', section: 'Create', danger: false},
        {id: 'prune', label: 'Prune stale containers…', hotkey: 'X', section: 'Maintenance', danger: true},
    ]
    const sections: MenuSection[] = [{path: 'Create', label: 'Create', icon: '', kind: 'group'}, {path: 'Maintenance', label: 'Maintenance', icon: '', kind: 'group'}]
    it('holds the repository action tree under its section headings behind Actions and runs an action', async () => {
        const {wrapper, dialog, user, run} = await popup('repository')
        await wrapper.setProps({items: sectioned, sections})
        expect(dialog.textContent).not.toContain('New container…')
        const actions = getByRole(dialog, 'button', {name: 'Actions'})
        expect(actions.querySelector('.ui-menu-chevron svg')).not.toBeNull()
        await user.click(actions)
        expect(getAllByRole(dialog, 'heading').map(heading => heading.textContent?.trim())).toEqual(expect.arrayContaining(['Create', 'Maintenance']))
        await user.click(getByRole(dialog, 'button', {name: 'Prune stale containers…'}))
        expect(run).toHaveBeenCalledWith('prune')
        expect(document.querySelector('[role="dialog"]')).toBeNull()
    })
    it('opens Actions as a flyout beside the menu on a desktop and returns with Escape', async () => {
        vi.stubGlobal('matchMedia', (media: string) => ({media, matches: media.includes('pointer: fine') && media.includes('min-width'), addEventListener() {}, removeEventListener() {}}))
        const {wrapper, dialog, user} = await popup('repository')
        await wrapper.setProps({items: sectioned, sections})
        const actions = getByRole(dialog, 'button', {name: 'Actions'})
        actions.focus()
        await user.keyboard('{ArrowRight}')
        const flyout = getByRole(dialog, 'group', {name: 'Actions'})
        expect(getByRole(flyout, 'heading', {name: 'Create'})).toBeTruthy()
        expect(getByRole(dialog, 'link', {name: 'Open repository view'})).toBeTruthy()
        expect(document.activeElement).toBe(getByRole(flyout, 'button', {name: 'New container…'}))
        await user.keyboard('{Escape}')
        expect(flyout.isConnected).toBe(false)
        expect(dialog.isConnected).toBe(true)
        expect(document.activeElement).toBe(actions)
    })
    it('replaces the menu with Actions and a back control on a narrow screen', async () => {
        const {wrapper, dialog, user} = await popup('repository')
        await wrapper.setProps({items: sectioned, sections})
        await user.click(getByRole(dialog, 'button', {name: 'Actions'}))
        expect(dialog.querySelector('[data-submenu-level].ui-submenu-flyout')).toBeNull()
        expect(dialog.textContent).not.toContain('Open repository view')
        expect(getByRole(dialog, 'heading', {name: 'Maintenance'})).toBeTruthy()
        await user.click(getByRole(dialog, 'button', {name: 'Back'}))
        expect(document.activeElement).toBe(getByRole(dialog, 'button', {name: 'Actions'}))
        expect(dialog.textContent).not.toContain('New container…')
    })
    it.each(['repository', 'container'] as const)('runs a %s action by its hotkey from the menu root', async level => {
        const {wrapper, dialog, run} = await popup(level)
        await wrapper.setProps({items: sectioned, sections})
        const event = new KeyboardEvent('keydown', {key: 'X', bubbles: true, cancelable: true})
        dialog.dispatchEvent(event)
        await flushPromises()
        expect(event.defaultPrevented).toBe(true)
        expect(run).toHaveBeenCalledWith('prune')
        expect(dialog.isConnected).toBe(false)
    })
    it('keeps complete tooltips for both live and historical session titles in clamped rows', async () => {
        const {wrapper, dialog} = await popup('session')
        const title = 'A very long session title that must wrap across several lines without making the popup grow forever'
        const liveRow = structuredClone(row)
        liveRow.card!.sessions[0]!.title = title
        liveRow.card!.sessions[0]!.session_id = 'live'
        await wrapper.setProps({row: liveRow, session: {agent: 'claude', id: 'historical', title}})
        const titles = dialog.querySelectorAll('.ui-session-title')
        expect(titles.length).toBeGreaterThanOrEqual(2)
        expect(Array.from(titles).filter(el => el.textContent === title)).toHaveLength(2)
        for (const el of titles) expect(el.getAttribute('title')).toBe(el.textContent)
    })
    it('gives the current session a "No status" placeholder pill only when it has no live state', async () => {
        const {wrapper, dialog} = await popup('session')
        const live = structuredClone(row)
        live.card!.sessions[0]!.session_id = 'live'
        await wrapper.setProps({row: live, session: {agent: 'claude', id: 'ended', title: 'Ended session'}})
        const placeholders = dialog.querySelectorAll('[aria-label="No status"]')
        expect(placeholders).toHaveLength(1)
        expect(placeholders[0]!.closest('a')?.textContent).toContain('Ended session')
        expect(placeholders[0]!.classList.contains('session-pill')).toBe(true)
        expect(dialog.querySelectorAll('.session-pill:not([aria-label="No status"])').length).toBeGreaterThanOrEqual(1)
        await wrapper.setProps({session: {agent: 'claude', id: 'live'}})
        expect(dialog.querySelector('[aria-label="No status"]')).toBeNull()
    })
    it('session lists addressable sibling sessions, marks current and delegates session actions', async () => {
        const {wrapper, dialog, user} = await popup('session')
        expect(getAllByRole(dialog, 'link').every(link => link.getAttribute('href')?.includes('/sessions/'))).toBe(true)
        await user.click(getByRole(dialog, 'button', {name: 'Own action'}))
        expect(wrapper.emitted('session-action')).toEqual([['own']])
    })
})
