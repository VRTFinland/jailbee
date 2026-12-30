import {getByRole, queryByRole} from '@testing-library/dom'
import userEvent, {PointerEventsCheckLevel} from '@testing-library/user-event'
import {flushPromises, mount} from '@vue/test-utils'
import {afterEach, describe, expect, it, vi} from 'vitest'
import {h} from 'vue'
import {createMemoryHistory, createRouter} from 'vue-router'
import {DASHBOARD, Dashboard} from '../dashboard'
import type {ActionMenuEntry, FrontPageView} from '../protocol'
import samples from '../test-data/protocol-samples.json'
import BreadcrumbPopup from './BreadcrumbPopup.vue'
import ContainerActions from './ContainerActions.vue'
import TitleBar from './TitleBar.vue'
import Menu from './ui/Menu.vue'

const wrappers: {unmount(): void}[] = []
const pointer = (wide: boolean) => vi.stubGlobal('matchMedia', (media: string) => ({media, matches: wide && media.includes('pointer: fine'), addEventListener() {}, removeEventListener() {}}))
afterEach(() => {
    wrappers.splice(0).reverse().forEach(wrapper => wrapper.unmount())
    vi.unstubAllGlobals()
})

const cases = [
    {kind: 'dropdown', trigger: 'Actions', shell: 'menu', opener: 'More', last: 'Other', childRole: 'menuitem', child: 'Inspect'},
    {kind: 'container actions', trigger: 'Actions for parent', shell: 'menu', opener: 'Child containers', last: 'Other', childRole: 'link', child: 'child'},
    {kind: 'breadcrumb', trigger: 'Switch', shell: 'dialog', opener: 'Repository', last: 'Other', childRole: 'button', child: 'Inspect'},
    {kind: 'quick settings', trigger: 'Quick settings', shell: 'dialog', opener: 'Jump to…', last: 'Jump to end', childRole: 'button', child: 'Start'},
] as const

async function setup(test: typeof cases[number], fullCard = false) {
    // jsdom does not hit-test the modal's scrim, so target the outside button directly.
    const user = userEvent.setup({pointerEventsCheck: PointerEventsCheckLevel.Never})
    const button = (label: string) => h('button', {type: 'button'}, label)
    const surface = () => getByRole(document.body, test.shell, {name: test.trigger})
    const findSurface = () => queryByRole(document.body, test.shell, {name: test.trigger})
    const rowRole = test.shell === 'menu' ? 'menuitem' : 'button'
    const row = (name: string) => getByRole(surface(), rowRole, {name})
    const opener = () => row(test.opener)
    const last = () => row(test.last)
    const child = () => queryByRole(surface(), test.childRole, {name: test.child})
        ?? (test.kind === 'container actions' ? queryByRole(surface(), 'button', {name: test.child}) : null)
    const back = () => queryByRole(surface(), rowRole, {name: 'Back'})
    const initial = () => queryByRole(surface(), rowRole, {name: test.opener})
    const view = structuredClone(samples.front_pages.agent_sessions) as FrontPageView
    const repo = view.repos[0]!
    const parent = {...repo.containers[0]!, name: 'parent', short_name: 'parent', cells: ['parent'], card: undefined}
    const card = repo.containers[0]!.card!
    const childRow = {...parent, name: 'child', short_name: 'child', cells: ['child'], card: fullCard ? {...card, cpu: {...card.cpu, percent: 42}} : undefined}
    repo.containers = [parent, childRow]
    const routeComponent = {render: () => h('div')}
    const router = createRouter({history: createMemoryHistory(), routes: [
        {path: '/', name: 'front', component: routeComponent},
        {path: '/repos/:prefix', name: 'repo', component: routeComponent},
        {path: '/containers/:name', name: 'container', component: routeComponent},
        {path: '/repos/:prefix/sessions/:agent/:sessionId', name: 'session', component: routeComponent},
    ]})
    await router.push(test.kind === 'quick settings' ? `/repos/${repo.prefix}/sessions/claude/current` : '/')
    const dashboard = new Dashboard(() => ({start() {}, stop() {}, send() {}}))
    dashboard.state.view = view
    const other = {id: 'other', label: 'Other', section: '', danger: false}
    const inspect = {...other, id: 'inspect', label: 'Inspect'}
    dashboard.state.actionMenus.parent = [{label: 'Child containers', items: [], child_containers: ['child']}, other]
    dashboard.state.actionMenus.child = [{id: 'child-action', label: 'Child action', section: '', danger: false}]
    dashboard.state.ownSessionMenus.parent = [
        {...other, id: 'jump', label: 'Jump to…', view: 'jump', context: 'session'},
        {...other, id: 'end', label: 'Jump to end', view: 'jump-end', context: 'session'},
    ]
    const breadcrumbItems: ActionMenuEntry[] = [{label: 'Repository', items: [inspect]}, other]
    const wrapper = mount({render() {
        return h('div', [button('Outside'), test.kind === 'dropdown'
            ? h(Menu, {label: test.trigger, items: [{kind: 'submenu', label: 'More', items: [{value: 'inspect', label: 'Inspect'}]}, {value: 'other', label: 'Other'}]}, {trigger: () => button(test.trigger)})
            : test.kind === 'container actions'
                ? h(ContainerActions, {name: 'parent'})
                : test.kind === 'breadcrumb'
                    ? fullCard
                        ? h(BreadcrumbPopup, {level: 'container', label: test.trigger, repos: view.repos, repo, row: childRow}, {default: () => button(test.trigger)})
                        : h(BreadcrumbPopup, {level: 'global', label: test.trigger, repos: view.repos, items: breadcrumbItems, listRepositories: false}, {default: () => button(test.trigger)})
                    : h(TitleBar, {title: 'Current session', context: 'session', container: 'parent', session: {agent: 'claude', id: 'current', models: []}})])
    }}, {attachTo: document.body, global: {plugins: [router], provide: {[DASHBOARD]: dashboard}}})
    wrappers.push(wrapper)
    const trigger = getByRole(document.body, 'button', {name: test.trigger})
    const outside = getByRole(document.body, 'button', {name: 'Outside'})
    const open = async () => {
        expect(findSurface()).toBeNull()
        await user.click(trigger)
        expect(surface()).toBeTruthy()
        if (test.kind === 'quick settings') {
            // Session actions are handed off from the session breadcrumb to Quick settings.
            await user.keyboard('{Escape}')
            await user.click(getByRole(document.body, 'button', {name: 'Current session'}))
            await user.click(getByRole(getByRole(document.body, 'dialog', {name: 'Current session'}), 'button', {name: test.opener}))
            await user.keyboard('{ArrowLeft}')
        }
        await flushPromises()
    }
    return {user, surface, findSurface, opener, last, child, initial, back, trigger, outside, open, router}
}

describe.each(cases)('$kind menu contract', test => {
    it.each([false, true])('navigates and dismisses by click and keyboard (wide fine pointer: %s)', async wide => {
        pointer(wide)
        const menu = await setup(test)
        await menu.open()
        menu.surface().focus()
        expect(document.activeElement).toBe(menu.surface())
        await menu.user.keyboard('{ArrowUp}')
        expect(document.activeElement).toBe(menu.last())
        await menu.user.keyboard('{ArrowUp}')
        expect(document.activeElement).toBe(menu.opener())
        await menu.user.keyboard('{ArrowDown}')
        expect(document.activeElement).toBe(menu.last())

        await menu.user.hover(menu.opener())
        expect(menu.child()).toBeNull()
        expect(document.activeElement).toBe(menu.last())
        await menu.user.click(menu.opener())
        expect(menu.child()).not.toBeNull()
        expect(document.activeElement).toBe(menu.child())
        if (test.kind === 'container actions') {
            await menu.user.click(menu.child()!)
            expect(getByRole(menu.surface(), 'link', {name: 'child'})).toBeTruthy()
            expect(queryByRole(menu.surface(), 'link', {name: 'Open child'})).toBeNull()
            expect(getByRole(menu.surface(), 'menuitem', {name: 'Child action'})).toBeTruthy()
            await menu.user.keyboard('{Escape}')
            expect(menu.child()).not.toBeNull()
        }
        if (wide) {
            expect(menu.back()).toBeNull()
            expect(menu.initial()).not.toBeNull()
            await menu.user.hover(menu.last())
            expect(document.activeElement).toBe(menu.child())
        } else {
            expect(menu.back()).not.toBeNull()
            expect(menu.initial()).toBeNull()
        }
        await menu.user.keyboard('{ArrowLeft}')
        expect(menu.child()).toBeNull()
        expect(document.activeElement).toBe(menu.opener())

        await menu.user.keyboard('{ArrowRight}')
        expect(menu.child()).not.toBeNull()
        expect(document.activeElement).toBe(menu.child())
        await menu.user.keyboard('{Escape}')
        expect(menu.findSurface()).not.toBeNull()
        expect(menu.child()).toBeNull()
        expect(document.activeElement).toBe(menu.opener())
        if (!wide) {
            await menu.user.click(menu.opener())
            await menu.user.click(menu.back()!)
            expect(menu.child()).toBeNull()
            expect(document.activeElement).toBe(menu.opener())
        }
        await menu.user.keyboard('{Escape}')
        expect(menu.findSurface()).toBeNull()
        await vi.waitFor(() => expect(document.activeElement).toBe(menu.trigger))

        await menu.open()
        await menu.user.click(menu.opener())
        await menu.user.click(menu.outside)
        expect(menu.findSurface()).toBeNull()
    })
})


describe.each([cases[1], cases[2]])('$kind card header contract', test => {
    it.each([false, true])('shows the full header only after entering a card (wide fine pointer: %s)', async wide => {
        pointer(wide)
        const menu = await setup(test, true)
        const header = () => menu.surface().querySelector('.ui-menu-card-header')
        const opener = () => getByRole(menu.surface(), 'button', {name: /^child$/})
        await menu.open()
        expect(header()).toBeNull()
        if (test.kind === 'container actions') await menu.user.click(menu.opener())
        expect(header()).toBeNull()

        await menu.user.click(opener())
        expect(header()?.querySelector('[data-container="child"]:not(.compact):not([data-row-density])')).toBeTruthy()
        const cardLink = () => getByRole(menu.surface(), 'link', {name: /^child$/})
        expect(cardLink().getAttribute('href')).toBe('/containers/child')
        expect(getByRole(header() as HTMLElement, 'link', {name: /^CPU 0\.42/})).toBeTruthy()
        expect(queryByRole(menu.surface(), 'link', {name: 'Open child'})).toBeNull()
        const action = getByRole(menu.surface(), test.kind === 'breadcrumb' ? 'button' : 'menuitem', {name: 'Child action'})
        expect(document.activeElement).toBe(action)
        await menu.user.keyboard('{ArrowUp}')
        expect(document.activeElement).toBe(cardLink())
        action.focus()
        await menu.user.keyboard('{ArrowDown}')
        expect(document.activeElement).toBe(wide ? action : menu.back())
        await menu.user.keyboard('{Escape}')
        expect(header()).toBeNull()
        expect(document.activeElement).toBe(opener())

        await menu.user.keyboard('{ArrowRight}')
        await menu.user.click(cardLink())
        await flushPromises()
        expect(menu.router.currentRoute.value.path).toBe('/containers/child')
        expect(menu.findSurface()).toBeNull()
    })
})
