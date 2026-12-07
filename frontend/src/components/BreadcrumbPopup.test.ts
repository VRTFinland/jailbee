import {mount, flushPromises, config} from '@vue/test-utils'
import {afterEach, describe, expect, it, vi} from 'vitest'
import {createMemoryHistory, createRouter} from 'vue-router'
import {getByRole, getAllByRole} from '@testing-library/dom'
import userEvent from '@testing-library/user-event'
import BreadcrumbPopup from './BreadcrumbPopup.vue'
import samples from '../test-data/protocol-samples.json'
import type {ActionMenuEntry, FrontPageView} from '../protocol'
import {Dashboard, DASHBOARD} from '../dashboard'

config.global.stubs.DialogPortal = {template: '<slot />'}
const wrappers: ReturnType<typeof mount>[] = []
afterEach(() => { wrappers.splice(0).forEach(wrapper => wrapper.unmount()); vi.unstubAllGlobals() })
const view = samples.front_pages.agent_sessions as FrontPageView
const repo = view.repos[0]!
const row = repo.containers[0]!
const own: ActionMenuEntry[] = [{id: 'own', label: 'Own action', section: '', danger: false}]

async function popup(level: 'global' | 'repository' | 'container' | 'session') {
    const router = createRouter({history: createMemoryHistory(), routes: [
        {path: '/', name: 'front', component: {template: '<div />'}},
        {path: '/repos/:prefix', name: 'repo', component: {template: '<div />'}},
        {path: '/containers/:name', name: 'container', component: {template: '<div />'}},
        {path: '/files/:name/:path(.*)*', name: 'container-files', component: {template: '<div />'}},
        {path: '/repos/:prefix/sessions/:agent/:sessionId', name: 'session', component: {template: '<div />'}},
    ]})
    await router.push('/')
    const dashboard = new Dashboard(() => ({start() {}, stop() {}, send() {}}))
    const run = vi.spyOn(dashboard, 'runMenuItem')
    const sibling = repo.containers[1]!
    dashboard.state.actionMenus[sibling.name] = [{id: 'sibling-action', label: 'Sibling action', section: '', danger: false}]
    const repos = [repo, {...repo, prefix: 'other', containers: []}]
    const wrapper = mount(BreadcrumbPopup, {attachTo: document.body, props: {
        level, label: 'Switch', repos, repo, row, session: {agent: 'claude', id: 'current'}, items: own,
    }, slots: {default: '<button>Switch</button>'}, global: {plugins: [router], provide: {[DASHBOARD]: dashboard}}})
    wrappers.push(wrapper)
    const user = userEvent.setup()
    await user.click(getByRole(wrapper.element, 'button', {name: 'Switch'}))
    return {wrapper, router, user, run, dashboard, dialog: getByRole(document.body, 'dialog', {name: 'Switch'})}
}

describe('breadcrumb sibling switcher', () => {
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
    it('opens the server child submenu as compact cards and navigates to a child', async () => {
        const {wrapper, dialog, user, router} = await popup('container')
        const child = {...repo.containers[1]!, name: 'child-one', short_name: 'child-one'}
        await wrapper.setProps({repo: {...repo, containers: [row]}, repos: [{...repo, containers: [row]}, {...repo, prefix: 'other', containers: [child]}], items: [
            {label: 'Child containers (1)', items: [], child_containers: ['child-one']},
        ]})
        await user.click(getByRole(dialog, 'button', {name: 'Child containers (1)'}))
        const card = dialog.querySelector('[data-container="child-one"]')!
        expect(card).toBeTruthy()
        await user.click(card.querySelector('.list-row-link')!)
        await flushPromises()
        expect(router.currentRoute.value.path).toBe('/containers/child-one')
        expect(dialog.isConnected).toBe(false)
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
    it('keeps unavailable own actions reachable by arrow keys with an accessible reason', async () => {
        const {wrapper, dialog, user, run} = await popup('container')
        await wrapper.setProps({items: [{id: 'blocked', label: 'Refused', hotkey: 'x', disabled: true, reason: 'Not permitted', section: '', danger: false}]})
        getByRole(dialog, 'link', {name: 'Open container view'}).focus()
        const refused = getByRole(dialog, 'button', {name: 'Refused'})
        for (let i = 0; i < 10 && document.activeElement !== refused; i++) await user.keyboard('{ArrowDown}')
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
    it('lists more than three repositories in the logo without a More row', async () => {
        const {wrapper, dialog} = await popup('global')
        await wrapper.setProps({repos: ['delta', 'alpha', repo.prefix, 'beta', 'gamma'].map(prefix => ({...repo, prefix}))})
        const destinations = getAllByRole(dialog, 'button').filter(button => ['delta', 'alpha', repo.prefix, 'beta', 'gamma'].includes(button.textContent?.trim() ?? ''))
        expect(destinations.map(button => button.textContent?.trim())).toEqual(['delta', 'alpha', repo.prefix, 'beta', 'gamma'])
        expect(getByRole(dialog, 'button', {name: repo.prefix}).getAttribute('aria-current')).toBe('true')
        expect(dialog.textContent).not.toContain('More')
    })
    it('omits the repository heading when only the current repository exists', async () => {
        const {wrapper, dialog} = await popup('repository')
        await wrapper.setProps({repos: [repo]})
        expect(dialog.querySelector('[role="heading"]')).toBeNull()
        expect(dialog.textContent).not.toContain('No repositories')
    })
    it('lists every other repository in activity order after actions', async () => {
        const {wrapper, dialog} = await popup('repository')
        await wrapper.setProps({repos: ['a', 'b', 'c', repo.prefix, 'd'].map(prefix => ({...repo, prefix}))})
        const links = getAllByRole(dialog, 'link')
        expect(links[0]!.textContent).toContain('Open repository view')
        const buttons = getAllByRole(dialog, 'button').filter(button => button.hasAttribute('data-submenu'))
        expect(buttons.map(button => button.textContent?.trim())).toEqual(['a', 'b', 'c', 'd'])
        expect(dialog.textContent).not.toContain('More')
        const action = getByRole(dialog, 'button', {name: 'Own action'})
        expect(Array.from(dialog.querySelectorAll('a[href], button, [role="heading"]')).map(row => row.textContent?.trim())).toEqual(['Open repository view', 'Own action', 'Repositories', 'a', 'b', 'c', 'd'])
        for (const button of buttons) expect(action.compareDocumentPosition(button) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy()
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
        await user.click(getByRole(card, 'button', {name: `Actions for ${sibling.name}`}))
        expect(dialog.isConnected).toBe(true)
        await user.click(getByRole(document.body, 'menuitem', {name: 'Sibling action'}))
        expect(run).toHaveBeenCalledWith('sibling-action')
        expect(dialog.isConnected).toBe(false)
    })
    it('explains an unavailable new-container action without dispatching it', async () => {
        const {dialog, user, dashboard, run} = await popup('global')
        dashboard.state.repositoryMenus.other = [{id: 'other-new', label: 'New container…', section: '', danger: false, disabled: true, reason: 'Quota exhausted'}]
        await user.click(getByRole(dialog, 'button', {name: 'other'}))
        const action = getByRole(dialog, 'button', {name: 'New container…'})
        expect(action.getAttribute('aria-disabled')).toBe('true')
        expect(document.getElementById(action.getAttribute('aria-describedby')!)?.textContent).toBe('Quota exhausted')
        await user.click(action)
        await user.keyboard('{Enter}')
        expect(run).not.toHaveBeenCalled()
        expect(dialog.isConnected).toBe(true)
    })
    it('runs the selected repository new-container action even for an empty repository', async () => {
        const {dialog, user, dashboard, run} = await popup('global')
        dashboard.state.repositoryMenus.other = [{id: 'other-new', label: 'New container…', section: '', danger: false}]
        await user.click(getByRole(dialog, 'button', {name: 'other'}))
        expect(getByRole(dialog, 'link', {name: 'Open repository view'}).getAttribute('href')).toBe('/repos/other')
        await user.click(getByRole(dialog, 'button', {name: 'New container…'}))
        expect(run).toHaveBeenCalledWith('other-new')
        expect(dialog.isConnected).toBe(false)
    })
    it('puts the container view and actions before compact sibling cards', async () => {
        const {dialog} = await popup('container')
        expect(getByRole(dialog, 'link', {name: 'Open container view'}).getAttribute('href')).toBe(`/containers/${row.name}`)
        expect(getByRole(dialog, 'heading', {name: 'Other containers'}).classList.contains('ui-menu-row-heading')).toBe(true)
        const open = getByRole(dialog, 'link', {name: 'Open container view'})
        const current = dialog.querySelector(`[data-container="${row.name}"]`)!
        const action = getByRole(dialog, 'button', {name: 'Own action'})
        const heading = getByRole(dialog, 'heading', {name: 'Other containers'})
        const sibling = dialog.querySelector(`[data-container="${repo.containers[1]!.name}"]`)!
        for (const [first, second] of [[open, current], [current, action], [action, heading], [heading, sibling]]) {
            expect(first!.compareDocumentPosition(second!) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy()
        }
        expect(current.querySelector(`a[href="/containers/${row.name}"]`)).not.toBeNull()
        for (const sibling of repo.containers.slice(1)) expect(dialog.querySelector(`[data-container="${sibling.name}"]`)).not.toBeNull()
    })
    it('omits the Other containers heading when the current container has no siblings', async () => {
        const {wrapper, dialog} = await popup('container')
        await wrapper.setProps({repo: {...repo, containers: [row]}})
        expect(dialog.textContent).not.toContain('Other containers')
        expect(getByRole(dialog, 'link', {name: 'Open container view'})).toBeTruthy()
    })
    it('opens a sibling card menu without closing the popup and executes its action', async () => {
        const {dialog, user, run} = await popup('container')
        const sibling = repo.containers[1]!
        const card = dialog.querySelector(`[data-container="${sibling.name}"]`) as HTMLElement
        expect(card.querySelector(`a[href="/containers/${sibling.name}"]`)).not.toBeNull()
        await user.click(getByRole(card, 'button', {name: `Actions for ${sibling.name}`}))
        expect(dialog.isConnected).toBe(true)
        await user.click(getByRole(document.body, 'menuitem', {name: 'Sibling action'}))
        expect(run).toHaveBeenCalledWith('sibling-action')
        expect(dialog.isConnected).toBe(false)
    })
    it.each(['mounts', 'outbox'] as const)('keeps a sibling %s dialog mounted after closing the popup', async kind => {
        const {dialog, user, dashboard, run} = await popup('container')
        const sibling = repo.containers[1]!
        const views = vi.spyOn(dashboard, 'actionView').mockReturnValue(() => {})
        dashboard.state.actionMenus[sibling.name] = [{id: kind, label: kind, view: kind, section: '', danger: false}]
        const card = dialog.querySelector(`[data-container="${sibling.name}"]`) as HTMLElement
        await user.click(getByRole(card, 'button', {name: `Actions for ${sibling.name}`}))
        await user.click(getByRole(document.body, 'menuitem', {name: kind}))
        await flushPromises()
        expect(dialog.isConnected).toBe(false)
        expect(getByRole(document.body, 'dialog', {name: new RegExp(kind === 'mounts' ? '^Mounts' : '^Outbox')})).toBeTruthy()
        expect(views.mock.calls.some(call => call[0] === kind && call[1] === sibling.name)).toBe(true)
        expect(run).not.toHaveBeenCalled()
    })
    it('renders the supplied own tree and executes its action, closing the popup', async () => {
        const {dialog, user, run} = await popup('repository')
        await user.click(getByRole(dialog, 'button', {name: 'Own action'}))
        expect(run).toHaveBeenCalledWith('own')
        expect(document.querySelector('[role="dialog"]')).toBeNull()
    })
    it('keeps complete tooltips for both live and historical session titles in clamped rows', async () => {
        const {wrapper, dialog} = await popup('session')
        const title = 'A very long session title that must wrap across several lines without making the popup grow forever'
        const liveRow = structuredClone(row)
        liveRow.card!.sessions[0]!.latest_task = title
        liveRow.card!.sessions[0]!.session_id = 'live'
        await wrapper.setProps({row: liveRow, session: {agent: 'claude', id: 'historical', title}})
        const titles = dialog.querySelectorAll('.ui-session-title')
        expect(titles.length).toBeGreaterThanOrEqual(2)
        expect(Array.from(titles).filter(el => el.textContent === title)).toHaveLength(2)
        for (const el of titles) expect(el.getAttribute('title')).toBe(el.textContent)
    })
    it('session lists addressable sibling sessions, marks current and delegates session actions', async () => {
        const {wrapper, dialog, user} = await popup('session')
        expect(getAllByRole(dialog, 'link').every(link => link.getAttribute('href')?.includes('/sessions/'))).toBe(true)
        await user.click(getByRole(dialog, 'button', {name: 'Own action'}))
        expect(wrapper.emitted('session-action')).toEqual([['own']])
    })
})
