import {config} from "@vue/test-utils"
config.global.stubs.DialogPortal = {template: "<slot />"}
import {flushPromises, mount} from "@vue/test-utils"
import {getByRole} from "@testing-library/dom"
import userEvent from "@testing-library/user-event"
import {afterEach, beforeEach, describe, expect, it, vi} from "vitest"
import {nextTick} from "vue"
import {createMemoryHistory, createRouter} from "vue-router"
import {DASHBOARD, Dashboard, type SocketLike} from "../dashboard"
import type {FrontPageView} from "../protocol"
import {PROTOCOL_VERSION} from "../protocol"
import {reloadSettings, updateSettings} from "../settings"
import type {SocketHandlers} from "../socket"
import {contextMenus, menuLabel} from "../test-data/contextMenus"
import FrontPage from "./FrontPage.vue"
import {orchestrationView, MENU_SECTIONS} from "../test-fixtures"

function viewWith(name: string, seq: number): FrontPageView {
    return {
        seq,
        gathered_at: "2026-11-21T12:00:00Z", stale: false, stale_reason: null,
        columns: [{name: "name", header: "NAME"}],
        repos: [{prefix: "alpha", containers: [{name, short_name: name, agent: null, state: "Running", phase: null, depth: 0, orchestrator: false, child_count: 0, child: null, cells: [name]}]}],
    }
}

async function openColumns(wrapper: ReturnType<typeof mount>) {
    await wrapper.get('button[aria-label="NAME column menu"]').trigger('keydown', {key: 'Enter'})
    const item = getByRole(document.body, 'menuitem', {name: 'Columns…'})
    item.click()
    await nextTick()
}

function setup(refreshMs = 60_000, openSettings = vi.fn()) {
    let handlers: SocketHandlers | null = null
    const send = vi.fn((_message: any) => true)
    const dashboard = new Dashboard((h): SocketLike => {
        handlers = h
        return {start() {}, stop() {}, send}
    })
    dashboard.start()
    handlers!.onConnectionChange?.(true)
    const push = (view: FrontPageView) => {
        handlers!.onMessage({type: "front_page", v: PROTOCOL_VERSION, view})
    }
    push(viewWith("alpha-1", 1))
    handlers!.onMessage(contextMenus({commands: false, names: ["alpha-1"]}))
    const router = createRouter({history: createMemoryHistory(), routes: [
        {path: "/", component: FrontPage},
        {path: "/containers/:name", name: "container", component: {template: "<div />"}},
        {path: "/repos/:prefix", name: "repo", component: {template: "<div />"}},
        {path: "/repos/:prefix/sessions", name: "repo-sessions", component: {template: "<div />"}},
    ]})
    void router.push("/")
    const wrapper = mount(FrontPage, {
        props: {refreshMs},
        global: {
            plugins: [router],
            provide: {[DASHBOARD]: dashboard, "open-settings": openSettings},
        },
    })
    return {wrapper, router, push, send, message: (message: any) => handlers!.onMessage(message)}
}

describe("FrontPage", () => {
    it('handles list keys from a focused sort header without taking horizontal arrows', async () => {
        updateSettings({containerLayout: 'list'})
        const {wrapper, push, message, router} = setup()
        const view = orchestrationView()
        push(view)
        message({type: 'view_settings', v: PROTOCOL_VERSION, columns: ['name'], sort_field: null, sort_desc: false, fields: [
            {name: 'name', label: 'NAME', sortable: true, sort_desc_first: false},
        ]})
        document.body.append(wrapper.element)
        try {
            await nextTick()
            const header = getByRole(wrapper.element, 'button', {name: /^NAME$/})
            header.focus()
            const press = async (value: string) => {
                const event = new KeyboardEvent('keydown', {key: value, bubbles: true, cancelable: true})
                header.dispatchEvent(event)
                await nextTick()
                return event.defaultPrevented
            }
            expect(await press('j')).toBe(true)
            expect(wrapper.get('tr.cursor').attributes('data-repo-heading')).toBe('alpha')
            header.focus()
            expect(await press('j')).toBe(true)
            expect(await press('ArrowRight')).toBe(false)
            expect(await press('ArrowLeft')).toBe(false)
            expect(wrapper.get('tr.cursor').attributes('data-container')).toBe('alpha-orch')
            // Enter opens the row's menu, not the container page (double-click does that).
            await press('Enter')
            await flushPromises()
            expect(router.currentRoute.value.path).toBe('/')
            await wrapper.get('tr[data-container="alpha-orch"] td').trigger('dblclick')
            await flushPromises()
            expect(router.currentRoute.value.path).toBe('/containers/alpha-orch')
        } finally { wrapper.unmount() }
    })

    it('previews drag widths without saving until release and supports keyboard resizing', async () => {
        updateSettings({containerLayout: 'list', detailsPaneOpen: true, detailsPaneWidth: 360})
        const {wrapper} = setup()
        const handle = wrapper.get('[role="separator"][aria-label="Resize container details"]')
        const pane = wrapper.get('aside[aria-label="Container details"]').element as HTMLElement
        const pointer = (target: EventTarget, kind: string, x: number) => {
            const event = new MouseEvent(kind, {clientX: x, button: 0, bubbles: true, cancelable: true})
            Object.defineProperty(event, 'pointerId', {value: 1})
            target.dispatchEvent(event)
        }
        const saved = () => localStorage.getItem('jailbee.detailsPaneWidth')
        try {
            pointer(handle.element, 'pointerdown', 600)
            pointer(window, 'pointermove', 555)
            await nextTick()
            expect(pane.style.width).toBe('405px')
            expect(saved()).toBe('360')
            pointer(window, 'pointerup', 555)
            expect(saved()).toBe('405')
            await nextTick()
            await handle.trigger('keydown', {key: 'ArrowLeft'})
            expect(pane.style.width).toBe('421px')
            expect(saved()).toBe('421')
            pointer(handle.element, 'pointerdown', 600)
            pointer(window, 'pointermove', 580)
            pointer(window, 'pointercancel', 580)
            await nextTick()
            expect(pane.style.width).toBe('421px')
            expect(saved()).toBe('421')
        } finally { wrapper.unmount() }
    })
    describe('details pane side', () => {
        // jsdom has no layout: give the workspace and the dock budget a size.
        function stubLayout(size: {width: number; height: number}, tableSpace = 500) {
            const original = HTMLElement.prototype.getBoundingClientRect
            vi.spyOn(HTMLElement.prototype, 'getBoundingClientRect').mockImplementation(function (this: HTMLElement) {
                if (this.classList.contains('workspace')) return DOMRect.fromRect(size)
                if (this.classList.contains('dock-budget')) return DOMRect.fromRect({width: tableSpace, height: 0})
                return original.call(this)
            })
            return (next: {width: number; height: number}) => {
                Object.assign(size, next)
                window.dispatchEvent(new Event('resize'))
                return nextTick()
            }
        }
        const pane = (wrapper: ReturnType<typeof mount>) => wrapper.find('aside[aria-label="Container details"]')
        afterEach(() => updateSettings({detailsPaneSide: 'right', detailsPaneHeight: null, detailsPaneOpen: true}))

        it('docks a bottom pane at 40% of the workspace and saves its dragged and keyed height', async () => {
            stubLayout({width: 1200, height: 800})
            updateSettings({containerLayout: 'list', detailsPaneOpen: true, detailsPaneSide: 'bottom'})
            const {wrapper} = setup()
            try {
                await nextTick()
                const aside = pane(wrapper).element as HTMLElement
                expect(aside.style.height).toBe('320px')
                expect(aside.style.width).toBe('')
                expect(wrapper.get('.list-layout').classes()).not.toContain('pane-docked')
                expect(wrapper.get('.workspace').classes()).toContain('pane-bottom')
                const handle = wrapper.get('[role="separator"][aria-label="Resize container details"]')
                expect(handle.attributes('aria-valuemax')).toBe('440')
                const pointer = (target: EventTarget, kind: string, y: number) => {
                    const event = new MouseEvent(kind, {clientY: y, button: 0, bubbles: true, cancelable: true})
                    Object.defineProperty(event, 'pointerId', {value: 1})
                    target.dispatchEvent(event)
                }
                pointer(handle.element, 'pointerdown', 500)
                pointer(window, 'pointermove', 470)
                await nextTick()
                expect(aside.style.height).toBe('350px')
                expect(localStorage.getItem('jailbee.detailsPaneHeight') ?? '').toBe('')
                pointer(window, 'pointerup', 470)
                expect(localStorage.getItem('jailbee.detailsPaneHeight')).toBe('350')
                await nextTick()
                await handle.trigger('keydown', {key: 'ArrowDown'})
                expect(aside.style.height).toBe('334px')
                expect(localStorage.getItem('jailbee.detailsPaneHeight')).toBe('334')
            } finally { wrapper.unmount() }
        })

        it('marks only a docked right pane as narrowing the table', async () => {
            stubLayout({width: 1200, height: 800})
            updateSettings({containerLayout: 'list', detailsPaneOpen: true, detailsPaneSide: 'right'})
            const {wrapper} = setup()
            try {
                await nextTick()
                expect(wrapper.get('.list-layout').classes()).toContain('pane-docked')
                expect(wrapper.get('.workspace').classes()).not.toContain('pane-bottom')
                expect((pane(wrapper).element as HTMLElement).style.width).toBe('360px')
            } finally { wrapper.unmount() }
        })

        it('follows the window under auto: right, bottom, then the drawer', async () => {
            const resize = stubLayout({width: 860, height: 800})
            updateSettings({containerLayout: 'list', detailsPaneOpen: true, detailsPaneSide: 'auto', detailsPaneWidth: 360})
            const {wrapper} = setup()
            try {
                await nextTick()
                expect((pane(wrapper).element as HTMLElement).style.width).toBe('360px')
                await resize({width: 859, height: 800})
                expect((pane(wrapper).element as HTMLElement).style.height).toBe('320px')
                await resize({width: 859, height: 559})
                expect(pane(wrapper).exists()).toBe(false)
                await wrapper.get('button[aria-label="Expand details"]').trigger('click')
                expect(wrapper.get('[role="dialog"]').text()).toContain('Container details')
                await resize({width: 599, height: 2000})
                expect(pane(wrapper).exists()).toBe(false)
            } finally { wrapper.unmount() }
        })

        it('keeps the pane collapsed when the side changes', async () => {
            stubLayout({width: 1200, height: 800})
            updateSettings({containerLayout: 'list', detailsPaneOpen: true, detailsPaneSide: 'bottom'})
            const {wrapper} = setup()
            try {
                await nextTick()
                await wrapper.get('button[aria-label="Collapse details"]').trigger('click')
                expect(pane(wrapper).exists()).toBe(false)
                updateSettings({detailsPaneSide: 'right'})
                await nextTick()
                expect(pane(wrapper).exists()).toBe(false)
                await wrapper.get('button[aria-label="Expand details"]').trigger('click')
                expect((pane(wrapper).element as HTMLElement).style.width).toBe('360px')
                updateSettings({detailsPaneSide: 'bottom'})
                await nextTick()
                expect((pane(wrapper).element as HTMLElement).style.height).toBe('320px')
            } finally { wrapper.unmount() }
        })

        it('keeps the details scroll position when the side changes', async () => {
            stubLayout({width: 1200, height: 800})
            updateSettings({containerLayout: 'list', detailsPaneOpen: true, detailsPaneSide: 'bottom'})
            const {wrapper} = setup()
            try {
                await nextTick()
                const body = wrapper.get('#list-details .pane-body').element as HTMLElement
                body.scrollTop = 120
                expect(body.scrollTop).toBe(120) // the premise: jsdom keeps a set scrollTop
                updateSettings({detailsPaneSide: 'right'})
                await nextTick()
                expect((pane(wrapper).element as HTMLElement).style.width).toBe('360px')
                const after = wrapper.get('#list-details .pane-body').element as HTMLElement
                expect(after).toBe(body)
                expect(after.scrollTop).toBe(120)
            } finally { wrapper.unmount() }
        })

        it('offers the side choice next to the layout toggle in the list layout only', async () => {
            updateSettings({containerLayout: 'list', detailsPaneSide: 'bottom'})
            const {wrapper} = setup()
            try {
                const controls = wrapper.findAll('.front-title button').map(button => button.attributes('aria-label'))
                expect(controls.slice(controls.indexOf('Show cards'), controls.indexOf('Show cards') + 2)).toEqual(['Show cards', 'Details pane: Bottom'])
                updateSettings({containerLayout: 'cards'})
                await nextTick()
                expect(wrapper.find('button[aria-label^="Details pane"]').exists()).toBe(false)
            } finally { wrapper.unmount() }
        })
    })

    it('keeps the cursor on the same container after reorder and remembers pane controls', async () => {
        updateSettings({containerLayout: 'list', detailsPaneOpen: true, detailsPaneWidth: 360})
        const {wrapper, push} = setup()
        const view = orchestrationView()
        push(view)
        await nextTick()
        await wrapper.get('tr[data-container="alpha-task-a"]').trigger('click')
        view.repos[0].containers.reverse()
        push({...view, seq: view.seq + 1})
        await nextTick()
        expect(wrapper.get('tr.cursor').attributes('data-container')).toBe('alpha-task-a')
        expect(wrapper.get('[aria-label="Container details"]').text()).toContain('task-a')
        await wrapper.get('button.pane-toggle').trigger('click')
        expect(wrapper.find('[aria-label="Container details"]').exists()).toBe(false)
        wrapper.unmount()
        reloadSettings()
        const next = setup().wrapper
        expect(next.find('[aria-label="Container details"]').exists()).toBe(false)
        await next.get('button[aria-label="Expand details"]').trigger('click')
        expect(next.find('[aria-label="Container details"]').exists()).toBe(true)
        next.unmount()
    })

    it('navigates and selects visible list rows with the keyboard', async () => {
        updateSettings({containerLayout: 'list', containerFilter: 'all', detailsPaneOpen: true})
        const {wrapper, push, message, router} = setup()
        push(orchestrationView())
        message({type: 'action_menus', v: PROTOCOL_VERSION, disabled: false})
        await nextTick()
        const key = async (value: string, options: KeyboardEventInit = {}) => {
            window.dispatchEvent(new KeyboardEvent('keydown', {key: value, cancelable: true, ...options}))
            await nextTick()
        }
        await key('j')
        expect(wrapper.get('tr.cursor').attributes('data-repo-heading')).toBe('alpha')
        await key(' ')
        expect(wrapper.find('tr.selected').exists()).toBe(false)
        await key('j')
        expect(wrapper.get('tr.cursor').attributes('data-container')).toBe('alpha-orch')
        await key('ArrowDown')
        expect(wrapper.get('[aria-label="Container details"]').text()).toContain('task-a')
        await key(' ')
        expect(wrapper.get('tr[data-container="alpha-task-a"]').classes()).toContain('selected')
        await key(' ')
        expect(wrapper.get('tr[data-container="alpha-task-a"]').classes()).not.toContain('selected')
        await key('k')
        await key('ArrowRight', {ctrlKey: true})
        expect(wrapper.get('tr.cursor').attributes('data-container')).toBe('alpha-orch')
        await key('k')
        expect(wrapper.get('tr.cursor').attributes('data-repo-heading')).toBe('alpha')
        expect(wrapper.find('tr[data-container].cursor').exists()).toBe(false)
        await key('Enter')
        await flushPromises()
        expect(router.currentRoute.value.path).toBe('/')
        wrapper.unmount()
    })

    it('focuses the filter and leaves fields and browser modifiers alone', async () => {
        updateSettings({containerLayout: 'list', containerFilter: 'all'})
        const {wrapper} = setup()
        document.body.append(wrapper.element)
        const input = document.createElement('input')
        document.body.append(input)
        try {
            const key = (target: EventTarget, value: string, options: KeyboardEventInit = {}) => {
                const event = new KeyboardEvent('keydown', {key: value, bubbles: true, cancelable: true, ...options})
                target.dispatchEvent(event)
                return event
            }
            input.focus()
            expect(key(input, 'j').defaultPrevented).toBe(false)
            await nextTick()
            expect(wrapper.find('tr.cursor').exists()).toBe(false)
            input.blur()
            expect(key(window, 'j', {metaKey: true}).defaultPrevented).toBe(false)
            await nextTick()
            expect(wrapper.find('tr.cursor').exists()).toBe(false)
            expect(key(window, '/').defaultPrevented).toBe(true)
            expect(document.activeElement?.getAttribute('aria-label')).toBe('Container filter: All')
        } finally { wrapper.unmount(); input.remove() }
    })

    it('opens docked details from the name link without navigating', async () => {
        updateSettings({containerLayout: 'list', detailsPaneOpen: false})
        const {wrapper, router} = setup()
        const link = wrapper.get('tr[data-container="alpha-1"] a[data-row-link]')
        expect(link.attributes('href')).toBe('/containers/alpha-1')
        await link.trigger('click')
        await flushPromises()
        expect(router.currentRoute.value.path).toBe('/')
        expect(wrapper.get('tr.cursor').attributes('data-container')).toBe('alpha-1')
        expect(wrapper.get('[aria-label="Container details"] .list-row-link').attributes('href')).toBe('/containers/alpha-1')
        expect(wrapper.get('[aria-label="Container details"]').text()).toContain('Open container')
        expect(wrapper.find('button[aria-label="Expand details"]').exists()).toBe(false)
        wrapper.unmount()
    })

    it.each([true, false])('opens the git section at the appropriate surface (docked: %s)', async docked => {
        vi.stubGlobal('innerWidth', docked ? 1280 : 390)
        updateSettings({containerLayout: 'list', detailsPaneOpen: false})
        const {wrapper, push, router, send, message} = setup()
        const view = viewWith('alpha-1', 2)
        view.columns.push({name: 'wt', header: 'WT'})
        view.repos[0].containers[0].cells.push('+12 -3')
        push(view)
        const original = Element.prototype.scrollIntoView
        const scroll = vi.fn()
        Element.prototype.scrollIntoView = scroll
        try {
            await nextTick()
            const link = wrapper.get('tr[data-container="alpha-1"] a[href$="section=git"]')
            await link.trigger('click')
            await flushPromises()
            if (!docked) {
                expect(router.currentRoute.value.fullPath).toBe('/containers/alpha-1?section=git')
                return
            }
            expect(router.currentRoute.value.path).toBe('/')
            expect(wrapper.get('tr.cursor').attributes('data-container')).toBe('alpha-1')
            expect(wrapper.get('aside[aria-label="Container details"]').text()).toContain('Loading details')
            const request = send.mock.calls.map(call => call[0]).find(call => call.type === 'container_details')
            const card = {sessions: [], cpu: {percent: null, limit_cores: null, load_level: 'ok'}, memory: {used_bytes: null, limit_bytes: null, load_level: 'ok'}, git: {ahead: 1, behind: 0}}
            message({type: 'container_details', v: PROTOCOL_VERSION, request_id: request.request_id,
                details: {name: 'alpha-1', card, history: [], uptime_seconds: 90, base_image: 'Ubuntu', mode: 'clone'}})
            await flushPromises()
            expect(scroll.mock.instances[0]).toBe(wrapper.get('aside [data-section="git"]').element)
            const changed = viewWith('alpha-1', 3)
            changed.columns = view.columns
            changed.repos[0].containers[0].cells.push('+12 -3')
            changed.repos[0].containers[0].agent = 'busy'
            push(changed)
            await flushPromises()
            const refresh = send.mock.calls.map(call => call[0]).filter(call => call.type === 'container_details').at(-1)
            expect(refresh.request_id).not.toBe(request.request_id)
            message({type: 'container_details', v: PROTOCOL_VERSION, request_id: refresh.request_id,
                details: {name: 'alpha-1', card, history: [], uptime_seconds: 91, base_image: 'Updated image', mode: 'clone'}})
            await flushPromises()
            expect(wrapper.get('aside').text()).toContain('Updated image')
            expect(scroll).toHaveBeenCalledTimes(1)
        } finally { wrapper.unmount(); Element.prototype.scrollIntoView = original; vi.unstubAllGlobals() }
    })

    it.each([true, false])('opens the collapsed pane on a plain row click, never on a key move (docked: %s)', async docked => {
        vi.stubGlobal('innerWidth', docked ? 1280 : 390)
        updateSettings({containerLayout: 'list', detailsPaneOpen: false})
        const {wrapper, push, router} = setup()
        push(orchestrationView())
        await nextTick()
        const surface = () => wrapper.find(docked ? 'aside[aria-label="Container details"]' : '[role="dialog"]')
        try {
            for (let step = 0; step < 2; step++) {
                window.dispatchEvent(new KeyboardEvent('keydown', {key: 'j', cancelable: true}))
                await nextTick()
            }
            expect(wrapper.get('tr.cursor').attributes('data-container')).toBe('alpha-orch')
            expect(surface().exists()).toBe(false)
            await wrapper.get('tr[data-container="alpha-task-b"]').trigger('click', {ctrlKey: true})
            expect(surface().exists()).toBe(false)
            await wrapper.get('tr[data-container="alpha-task-a"]').trigger('click')
            await flushPromises()
            expect(router.currentRoute.value.path).toBe('/')
            expect(wrapper.get('tr.cursor').attributes('data-container')).toBe('alpha-task-a')
            expect(surface().text()).toContain('task-a')
        } finally { wrapper.unmount(); vi.unstubAllGlobals() }
    })

    it('moves arrows on from the row holding a focused inner link or button and keeps one row in the tab order', async () => {
        updateSettings({containerLayout: 'list', detailsPaneOpen: false})
        const {wrapper, push} = setup()
        const view = orchestrationView()
        view.columns.push({name: 'mounts', header: 'MOUNTS'})
        for (const row of view.repos[0].containers) row.cells.push('—')
        push(view)
        document.body.append(wrapper.element)
        try {
            await nextTick()
            const tabStops = () => wrapper.findAll('tr[data-container], tr[data-repo-heading]').filter(row => row.attributes('tabindex') === '0').map(row => row.attributes('data-container') ?? row.attributes('data-repo-heading'))
            // Without a cursor the first row, the repository heading, takes the tab stop.
            expect(tabStops()).toEqual(['alpha'])
            window.dispatchEvent(new KeyboardEvent('keydown', {key: 'j', cancelable: true}))
            await nextTick()
            expect(tabStops()).toEqual(['alpha'])
            const press = (target: HTMLElement, key: string) => {
                const event = new KeyboardEvent('keydown', {key, bubbles: true, cancelable: true})
                target.dispatchEvent(event)
                return event.defaultPrevented
            }
            const link = wrapper.get('tr[data-container="alpha-orch"] a[data-row-link]').element as HTMLElement
            link.focus()
            // The cursor is on the heading, but the arrow starts from the row holding the focused link.
            expect(press(link, 'ArrowDown')).toBe(true)
            await nextTick()
            expect(wrapper.get('tr.cursor').attributes('data-container')).toBe('alpha-task-a')
            expect(tabStops()).toEqual(['alpha-task-a'])
            const editor = wrapper.get('tr[data-container="alpha-orch"] button[aria-label^="Mounts for"]').element as HTMLElement
            editor.focus()
            // The cursor is already on alpha-task-a; the arrow still starts from alpha-orch, not the cursor.
            expect(press(editor, 'ArrowDown')).toBe(true)
            await nextTick()
            expect(wrapper.get('tr.cursor').attributes('data-container')).toBe('alpha-task-a')
            expect(tabStops()).toEqual(['alpha-task-a'])
            expect(document.activeElement).toBe(wrapper.get('tr[data-container="alpha-task-a"]').element)
            expect(wrapper.find('aside[aria-label="Container details"]').exists()).toBe(false)
            for (const key of ['Enter', ' ']) {
                const focusedEditor = wrapper.get('tr[data-container="alpha-task-a"] button[aria-label^="Mounts for"]').element as HTMLElement
                focusedEditor.focus()
                expect(press(focusedEditor, key)).toBe(false)
            }
        } finally { wrapper.unmount() }
    })

    it('moves focus to the clicked row so a later arrow starts there', async () => {
        updateSettings({containerLayout: 'list', detailsPaneOpen: true})
        const {wrapper, push} = setup()
        push(orchestrationView())
        document.body.append(wrapper.element)
        try {
            await nextTick()
            const row = wrapper.get('tr[data-container="alpha-task-a"]')
            await row.get('td').trigger('click')
            expect(document.activeElement).toBe(row.element)
            const event = new KeyboardEvent('keydown', {key: 'ArrowUp', bubbles: true, cancelable: true})
            row.element.dispatchEvent(event)
            await nextTick()
            expect(event.defaultPrevented).toBe(true)
            expect(wrapper.get('tr.cursor').attributes('data-container')).toBe('alpha-orch')
        } finally { wrapper.unmount() }
    })

    it('shows details for the clicked row without navigating', async () => {
        updateSettings({containerLayout: 'list'})
        const {wrapper, send, router} = setup()
        wrapper.vm.$.appContext.provides[DASHBOARD as symbol].state.connected = true
        await wrapper.get('tr[data-container="alpha-1"]').trigger('click')
        expect(router.currentRoute.value.path).toBe('/')
        expect(wrapper.get('[aria-label="Container details"]').text()).toContain('alpha-1')
        expect(send.mock.calls.map(call => call[0])).toContainEqual(expect.objectContaining({type: 'container_details', name: 'alpha-1'}))
        wrapper.unmount()
    })
    it("chooses columns through the list header and saves the selection", async () => {
        updateSettings({containerLayout: 'list'})
        const {wrapper, message, send} = setup()
        message({type: 'view_settings', v: PROTOCOL_VERSION, columns: ['name', 'cpu'], sort_field: null, sort_desc: false, fields: [
            {name: 'name', label: 'NAME', sortable: true, sort_desc_first: false},
            {name: 'cpu', label: 'CPU', sortable: true, sort_desc_first: true},
            {name: 'state', label: 'STATE', sortable: false, sort_desc_first: false},
        ]})
        await nextTick()
        await openColumns(wrapper)
        const dialog = wrapper.get('[role="dialog"]').element as HTMLElement
        const name = getByRole(dialog, 'checkbox', {name: 'NAME'}) as HTMLInputElement
        expect(name.checked).toBe(true)
        expect(name.disabled).toBe(true)
        const state = getByRole(dialog, 'checkbox', {name: 'STATE'}) as HTMLInputElement
        expect(state.checked).toBe(false)
        state.checked = true
        state.dispatchEvent(new Event('change', {bubbles: true}))
        await nextTick()
        expect(send).toHaveBeenCalledWith(expect.objectContaining({type: 'set_view_settings', v: PROTOCOL_VERSION, columns: ['name', 'cpu', 'state'], sort_field: null, sort_desc: false}))
        wrapper.unmount()
    })
    it('navigates on a name click when details are not docked', async () => {
        vi.stubGlobal('innerWidth', 390)
        updateSettings({containerLayout: 'list', detailsPaneOpen: false})
        const {wrapper, router} = setup()
        await wrapper.get('a[data-row-link]').trigger('click')
        await flushPromises()
        expect(router.currentRoute.value.path).toBe('/containers/alpha-1')
        expect(wrapper.find('[role="dialog"]').exists()).toBe(false)
        wrapper.unmount()
        vi.unstubAllGlobals()
    })
    it('opens and closes the phone drawer from the floating control', async () => {
        vi.stubGlobal('innerWidth', 390)
        updateSettings({containerLayout: 'list', detailsPaneOpen: false})
        const {wrapper} = setup()
        const toggle = 'button[aria-label="Expand details"]'
        try {
            expect(wrapper.find('[role="dialog"]').exists()).toBe(false)
            await wrapper.get(toggle).trigger('click')
            expect(wrapper.get('[role="dialog"]').text()).toContain('Container details')
            expect(wrapper.find(toggle).exists()).toBe(false)
            await wrapper.get('button[aria-label="Close details"]').trigger('click')
            expect(wrapper.find('[role="dialog"]').exists()).toBe(false)
            expect(wrapper.find(toggle).exists()).toBe(true)
        } finally { wrapper.unmount(); vi.unstubAllGlobals() }
    })

    it('updates docked details while navigating rows at medium widths', async () => {
        vi.stubGlobal('innerWidth', 1000)
        updateSettings({containerLayout: 'list', detailsPaneOpen: true})
        const {wrapper, push, message} = setup()
        push(orchestrationView())
        message({type: 'action_menus', v: PROTOCOL_VERSION, disabled: false})
        await nextTick()
        for (let step = 0; step < 2; step++) {
            window.dispatchEvent(new KeyboardEvent('keydown', {key: 'j', cancelable: true}))
            await nextTick()
        }
        expect(wrapper.find('[role="dialog"]').exists()).toBe(false)
        window.dispatchEvent(new KeyboardEvent('keydown', {key: 'j', cancelable: true}))
        await nextTick()
        expect(wrapper.get('tr.cursor').attributes('data-container')).toBe('alpha-task-a')
        const pane = wrapper.get('aside[aria-label="Container details"]')
        expect(pane.get('a.list-row-link').attributes('href')).toBe('/containers/alpha-task-a')
        expect(wrapper.find('[role="dialog"]').exists()).toBe(false)
        wrapper.unmount()
        vi.unstubAllGlobals()
    })
    it('keeps rapid column toggles before the server replies', async () => {
        updateSettings({containerLayout: 'list'})
        const {wrapper, message, send} = setup()
        message({type: 'view_settings', v: PROTOCOL_VERSION, columns: ['name'], sort_field: null, sort_desc: false, fields: [
            {name: 'name', label: 'NAME', sortable: true, sort_desc_first: false},
            {name: 'cpu', label: 'CPU', sortable: true, sort_desc_first: true},
            {name: 'state', label: 'STATE', sortable: false, sort_desc_first: false},
        ]})
        await nextTick()
        await openColumns(wrapper)
        const dialog = wrapper.get('[role="dialog"]').element as HTMLElement
        for (const label of ['CPU', 'STATE']) {
            const input = getByRole(dialog, 'checkbox', {name: label}) as HTMLInputElement
            input.checked = true
            input.dispatchEvent(new Event('change', {bubbles: true}))
            await nextTick()
        }
        expect(send).toHaveBeenLastCalledWith(expect.objectContaining({type: 'set_view_settings', columns: ['name', 'cpu', 'state']}))
        wrapper.unmount()
    })
    it('shows a rejected column change and restores the confirmed selection', async () => {
        updateSettings({containerLayout: 'list'})
        const {wrapper, message, send} = setup()
        message({type: 'view_settings', v: PROTOCOL_VERSION, columns: ['name'], sort_field: null, sort_desc: false, fields: [
            {name: 'name', label: 'NAME', sortable: true, sort_desc_first: false},
            {name: 'cpu', label: 'CPU', sortable: true, sort_desc_first: true},
        ]})
        await nextTick()
        await openColumns(wrapper)
        const dialog = wrapper.get('[role="dialog"]').element as HTMLElement
        const input = getByRole(dialog, 'checkbox', {name: 'CPU'}) as HTMLInputElement
        input.checked = true
        input.dispatchEvent(new Event('change', {bubbles: true}))
        await nextTick()
        expect(getByRole(dialog, 'status').textContent).toContain('Saving')
        const request = send.mock.calls.at(-1)![0]
        message({type: 'view_settings_error', v: PROTOCOL_VERSION, request_id: request.request_id, message: 'Rejected'})
        await nextTick()
        expect(getByRole(dialog, 'alert').textContent).toBe('Rejected')
        expect(input.checked).toBe(false)
        wrapper.unmount()
    })
    it('reorders columns using accessible buttons', async () => {
        updateSettings({containerLayout: 'list'})
        const {wrapper, message, send} = setup()
        message({type: 'view_settings', v: PROTOCOL_VERSION, columns: ['name', 'cpu', 'state'], sort_field: null, sort_desc: false, fields: [
            {name: 'name', label: 'NAME', sortable: true, sort_desc_first: false},
            {name: 'cpu', label: 'CPU', sortable: true, sort_desc_first: true},
            {name: 'state', label: 'STATE', sortable: true, sort_desc_first: false},
        ]})
        await nextTick()
        await openColumns(wrapper)
        await wrapper.get('button[aria-label="Move STATE up"]').trigger('click')
        expect(send).toHaveBeenCalledWith(expect.objectContaining({type: 'set_view_settings', v: PROTOCOL_VERSION, columns: ['name', 'state', 'cpu'], sort_field: null, sort_desc: false}))
        wrapper.unmount()
    })
    it('reorders enabled columns by dragging without moving name', async () => {
        updateSettings({containerLayout: 'list'})
        const {wrapper, message, send} = setup()
        message({type: 'view_settings', v: PROTOCOL_VERSION, columns: ['name', 'cpu', 'state'], sort_field: 'cpu', sort_desc: true, fields: [
            {name: 'name', label: 'NAME', sortable: true, sort_desc_first: false},
            {name: 'cpu', label: 'CPU', sortable: true, sort_desc_first: true},
            {name: 'state', label: 'STATE', sortable: true, sort_desc_first: false},
        ]})
        await nextTick()
        await openColumns(wrapper)
        const rows = wrapper.findAll('.column-row')
        expect(rows.map(row => row.get('label').text().trim())).toEqual(['NAME', 'CPU', 'STATE'])
        expect(rows[0].attributes('draggable')).toBe('false')
        await rows[2].trigger('dragstart')
        await rows[0].trigger('drop')
        expect(send).not.toHaveBeenCalled()
        await rows[2].trigger('dragstart')
        await rows[1].trigger('drop')
        expect(send).toHaveBeenCalledWith(expect.objectContaining({type: 'set_view_settings', v: PROTOCOL_VERSION, columns: ['name', 'state', 'cpu'], sort_field: 'cpu', sort_desc: true}))
        wrapper.unmount()
    })

    it("renders rich list cells and preserves unknown column text", async () => {
        updateSettings({containerLayout: 'list'})
        const {wrapper, push} = setup()
        const view = viewWith('alpha-1', 2)
        const names = ['name', 'cpu', 'mem_pct', 'agent_compact', 'wt', 'ahead_count', 'conflict', 'pr', 'outbox', 'children', 'state', 'custom']
        view.columns = names.map(name => ({name, header: name}))
        const row = view.repos[0].containers[0]
        row.cells = ['alpha-1', '45%', '50%', 'busy', '+12 -3', '2', 'conflict', '#42', '3', '1/2', 'Running', 'plain value']
        row.card = {cpu: {percent: 45, limit_cores: 2, load_level: 'ok'}, memory: {used_bytes: 50, limit_bytes: 100, load_level: 'mid'}, git: {ahead: 2, behind: 0}, sessions: [{agent: 'claude', state: 'busy', activity_age_seconds: 120}], pr: {number: 42, state: 'open', slug: 'example/repo'}}
        row.orchestrator = true; row.child_count = 2; row.active_child_count = 1
        push(view)
        await nextTick()
        const cells = wrapper.get('tr[data-container="alpha-1"]').findAll('td')
        expect(cells[1].find('[data-resource-bar]').exists()).toBe(true)
        expect(cells[2].find('[data-resource-bar]').exists()).toBe(true)
        expect(cells[3].get('[role="img"]').attributes('aria-label')).toContain('working')
        expect(cells[3].get('[role="img"]').attributes('title')).toContain('claude')
        expect(cells[3].text()).toBe('')
        expect(cells[4].find('[data-additions]').text()).toBe('+12')
        expect(cells[4].find('[data-deletions]').text()).toBe('-3')
        expect(cells[5].text()).toContain('2')
        expect(cells[6].get('a').attributes('title')).toBe('conflict')
        expect(cells[6].text()).toBe('')
        expect(cells[7].get('a').attributes('href')).toBe('https://github.com/example/repo/pull/42')
        expect(cells[8].text()).toContain('3')
        expect(cells[9].text()).toContain('1/2')
        expect(cells[10].get('[role="img"]').attributes('aria-label')).toBe('running')
        expect(cells[11].text()).toBe('plain value')
        wrapper.unmount()
    })
    it.each([
        {width: 1280, eink: false, list: true},
        {width: 390, eink: false, list: false},
        {width: 1280, eink: true, list: false},
    ])("defaults to list=$list at $width px (e-ink=$eink)", async ({width, eink, list}) => {
        vi.stubGlobal("matchMedia", (query: string) => ({
            matches: query === "(width >= 900px)" && width >= 900,
            addEventListener() {}, removeEventListener() {},
        }))
        updateSettings({einkMode: eink})
        const {wrapper} = setup()
        try {
            await nextTick()
            expect(wrapper.find('table[aria-label="Containers"]').exists()).toBe(list)
            expect(wrapper.find('li[data-container="alpha-1"]').exists()).toBe(!list)
        } finally {
            wrapper.unmount()
        }
    })

    it("remembers the title bar layout choice across reloads, overriding width and e-ink", async () => {
        updateSettings({einkMode: true})
        const initial = setup().wrapper
        const toggle = () => initial.get('header button[aria-label="Show list"]')
        expect(initial.find('header button[aria-label="Container filter: All"]').exists()).toBe(true)
        await toggle().trigger('click')
        expect(initial.find('table[aria-label="Containers"]').exists()).toBe(true)
        initial.unmount()

        reloadSettings()
        const reloaded = setup().wrapper
        expect(reloaded.find('table[aria-label="Containers"]').exists()).toBe(true)
        await reloaded.get('header button[aria-label="Show cards"]').trigger('click')
        expect(reloaded.find('li[data-container="alpha-1"]').exists()).toBe(true)
        reloaded.unmount()

        updateSettings({einkMode: false})
        vi.stubGlobal('matchMedia', (query: string) => ({
            matches: query === '(width >= 900px)', addEventListener() {}, removeEventListener() {},
        }))
        reloadSettings()
        const desktop = setup().wrapper
        expect(desktop.find('li[data-container="alpha-1"]').exists()).toBe(true)
        desktop.unmount()
    })

    it("renders repository headings and a linked family tree with the snapshot's cells", async () => {
        updateSettings({containerLayout: 'list'})
        const {wrapper, push, router} = setup()
        const view = orchestrationView()
        view.columns.push({name: 'doing', header: 'DOING'})
        const rows = view.repos[0].containers
        rows[0].agent = 'waiting'
        rows[0].cells.push('Review requested')
        rows[1].agent = 'busy'
        rows[1].cells.push('Running tests')
        rows[2].create_phase = 'Provisioning'
        view.columns.push({name: 'state', header: 'ST'})
        for (const row of rows) row.cells[2] = ''
        push(view)
        await nextTick()

        const table = wrapper.get('table')
        expect(table.findAll('th[scope="col"]').map(cell => cell.text()).slice(0, 2)).toEqual(['NAME', 'DOING'])
        const group = table.get('tbody[data-repo="alpha"]')
        const header = group.get('th[scope="rowgroup"]')
        expect(header.text()).toContain('1 waiting')
        expect(header.text()).toContain('1 working')
        expect(header.find('button[aria-label="Actions for repository alpha"]').exists()).toBe(true)
        expect(group.findAll('tr[data-container]').map(row => row.attributes('data-container'))).toEqual(['alpha-orch', 'alpha-task-a', 'alpha-task-b'])
        expect(group.get('[data-container="alpha-orch"]').text()).not.toContain('└')
        const child = group.get('[data-container="alpha-task-a"]')
        expect(child.text()).toContain('└')
        expect(child.text()).toContain('Running tests')
        expect(group.get('[data-container="alpha-task-b"] [role="img"]').attributes('title')).toBe('Creating · Provisioning')
        const link = child.get('a')
        expect(link.text()).toBe('task-a')
        await link.trigger('click')
        await flushPromises()
        expect(router.currentRoute.value.path).toBe('/')
        expect(wrapper.get('tr.cursor').attributes('data-container')).toBe('alpha-task-a')
        wrapper.unmount()
    })

    it('keeps the active filter and folded repositories when switching layouts', async () => {
        updateSettings({containerLayout: 'list', containerFilter: 'active'})
        const {wrapper, push} = setup()
        const view = orchestrationView()
        view.filters = {active: {visible: ['alpha-orch', 'alpha-task-a'], context: ['alpha-orch']}}
        push(view)
        await nextTick()
        const button = (label: string) => getByRole(wrapper.element, 'button', {name: label})
        expect(wrapper.find('[data-container="alpha-task-a"]').exists()).toBe(true)
        expect(wrapper.find('[data-container="alpha-task-b"]').exists()).toBe(false)
        button('Collapse repository alpha').click()
        await nextTick()
        expect(wrapper.findAll('[data-container]')).toHaveLength(0)
        button('Show cards').click()
        await nextTick()
        expect(wrapper.findAll('[data-container]')).toHaveLength(0)
        expect(button('Expand repository alpha').getAttribute('aria-expanded')).toBe('false')
        button('Expand repository alpha').click()
        await nextTick()
        expect(wrapper.find('li[data-container="alpha-task-a"]').exists()).toBe(true)
        expect(wrapper.find('[data-container="alpha-task-b"]').exists()).toBe(false)
        button('Show list').click()
        await nextTick()
        expect(wrapper.find('tr[data-container="alpha-task-a"]').exists()).toBe(true)
        expect(wrapper.find('[data-container="alpha-task-b"]').exists()).toBe(false)
        wrapper.unmount()
    })

    it('uses the same row actions and bulk selection in list and cards', async () => {
        updateSettings({containerLayout: 'list'})
        const {wrapper, push, send, message, router} = setup()
        const view = orchestrationView()
        view.columns.push({name: 'state', header: 'ST'})
        for (const item of view.repos[0].containers) item.cells.push('')
        push(view)
        message(contextMenus({commands: true, names: view.repos[0].containers.map(row => row.name)}))
        await nextTick()

        const row = (name: string) => wrapper.get(`tr[data-container="${name}"]`)
        const trigger = 'button[aria-label="Actions for orch"]'
        expect(row('alpha-orch').find(trigger).exists()).toBe(true)
        await row('alpha-orch').get(trigger).trigger('click')
        expect(row('alpha-orch').get(trigger).attributes('aria-expanded')).toBe('true')
        await row('alpha-orch').get(trigger).trigger('click')
        await row('alpha-orch').trigger('contextmenu')
        expect(row('alpha-orch').get(trigger).attributes('aria-expanded')).toBe('true')
        await row('alpha-orch').get(trigger).trigger('click')

        await row('alpha-orch').trigger('click', {ctrlKey: true})
        await row('alpha-orch').get(trigger).trigger('click')
        expect(row('alpha-orch').get(trigger).attributes('aria-expanded')).toBe('true')
        await row('alpha-orch').get(trigger).trigger('click')
        await row('alpha-task-b').trigger('click', {shiftKey: true})
        expect(router.currentRoute.value.path).toBe('/')
        expect(wrapper.get('[role="toolbar"]').text()).toContain('3 selected')
        await wrapper.get('header button[aria-label="Show cards"]').trigger('click')
        expect(wrapper.get('[role="toolbar"]').text()).toContain('3 selected')
        expect(wrapper.findAll('li.selected[data-container]')).toHaveLength(3)
        await wrapper.get('header button[aria-label="Show list"]').trigger('click')
        expect(wrapper.findAll('tr.selected[data-container]')).toHaveLength(3)
        message({type: 'action_state', v: PROTOCOL_VERSION, entries: [{
            entry_id: 123, argv: ['restart', 'alpha-orch'], target: 'alpha-orch', origin: 'Phone', state: 'running', finished: false,
        }]})
        await nextTick()
        expect(row('alpha-orch').get('[role="img"][title="restart alpha-orch"]').attributes('aria-label')).toBe('restart alpha-orch')
        const current = send.mock.calls.map(call => call[0]).filter(m => m.type === 'get_bulk_actions').at(-1)
        expect(current.targets).toEqual(['alpha-orch', 'alpha-task-a', 'alpha-task-b'])
        message({type: 'bulk_actions', v: PROTOCOL_VERSION, request_id: current.request_id, actions: [{verb: 'restart', label: 'Restart'}]})
        await nextTick()
        getByRole(wrapper.get<HTMLElement>('[role="toolbar"]').element, 'button', {name: 'Restart'}).click()
        expect(send.mock.calls.at(-1)![0]).toMatchObject({type: 'run_bulk_action', verb: 'restart', targets: current.targets})
        wrapper.unmount()
    })

    it("opens a repository's Session history from its heading menu while commands are disabled", async () => {
        const {wrapper, router} = setup()
        await wrapper.get('[aria-label="Actions for repository alpha"]').trigger("click")
        await flushPromises()
        const items = Array.from(document.querySelectorAll<HTMLElement>("[role=menuitem]"))
        expect(items.map(menuLabel)).toEqual(["Session history", "Global"])
        items[0].click()
        await flushPromises()
        expect(router.currentRoute.value.name).toBe("repo-sessions")
        wrapper.unmount()
    })

    it("shows the host bar in the title bar only when the server sends host status", async () => {
        const {wrapper, push} = setup()
        expect(wrapper.find(".host-bar").exists()).toBe(false)
        push({...viewWith("alpha-1", 2), host: {segments: [{kind: "mem", label: "Mem", text: "1.0G/2.0G", short: "50%", fraction: 0.5, level: "crit"}]}})
        await nextTick()
        expect(wrapper.get(".host-bar [data-kind='mem']").attributes("data-level")).toBe("crit")
        push(viewWith("alpha-1", 3))
        await nextTick()
        expect(wrapper.find(".host-bar").exists()).toBe(false)
        wrapper.unmount()
    })

    it.each(['shift', 'ctrl', 'long'] as const)('starts selection by %s, toggles, selects visible ranges, runs a bulk verb and resets', async gesture => {
        updateSettings({containerFilter: 'all'})
        const {wrapper, push, send, message} = setup()
        const view = viewWith('alpha-1', 2)
        const row = view.repos[0]!.containers[0]!
        view.repos[0]!.containers = [row, {...row, name: 'alpha-2', cells: ['alpha-2']}, {...row, name: 'alpha-3', cells: ['alpha-3']}]
        push(view)
        message({type: 'action_menus', v: PROTOCOL_VERSION, disabled: false})
        await nextTick()
        const link = (name: string) => wrapper.get(`[data-container="${name}"] .list-row-link`)
        if (gesture === 'long') {
            await link('alpha-1').trigger('pointerdown', {pointerType: 'touch', button: 0})
            await vi.advanceTimersByTimeAsync(600)
            await link('alpha-1').trigger('pointerup')
            await link('alpha-1').trigger('click')
        } else await wrapper.get('[data-container="alpha-1"]').trigger('click', {shiftKey: gesture === 'shift', ctrlKey: gesture === 'ctrl'})
        expect(wrapper.vm.$route.path).toBe('/')
        expect(wrapper.get('[role="toolbar"]').text()).toContain('1 selected')
        expect(wrapper.get('[data-container="alpha-1"]').classes()).toContain('selected')
        expect(wrapper.find('[role="dialog"]').exists()).toBe(false)
        expect(wrapper.find('[role="toolbar"] [role="status"]').text()).toBe('1 selected')
        await wrapper.get('[data-container="alpha-3"]').trigger('click', {shiftKey: true})
        expect(wrapper.get('[role="toolbar"]').text()).toContain('3 selected')
        await wrapper.get('[data-container="alpha-2"]').trigger('click', {ctrlKey: true})
        expect(wrapper.get('[role="toolbar"]').text()).toContain('2 selected')
        await link('alpha-3').trigger('click')
        expect(wrapper.get('[role="toolbar"]').text()).toContain('1 selected')
        expect(wrapper.find('[role="dialog"]').exists()).toBe(false)
        const requests = send.mock.calls.map(call => call[0]).filter(m => m.type === 'get_bulk_actions')
        const current = requests.at(-1)
        expect(current.targets).toEqual(['alpha-1'])
        // A late intersection for an older selection must never replace the current one.
        message({type: 'bulk_actions', v: PROTOCOL_VERSION, request_id: current.request_id, actions: [{verb: 'restart', label: 'Restart'}]})
        message({type: 'bulk_actions', v: PROTOCOL_VERSION, request_id: requests[0].request_id, actions: [{verb: 'destroy', label: 'Destroy…'}]})
        await nextTick()
        expect(wrapper.get('[role="toolbar"]').text()).not.toContain('Destroy')
        await wrapper.get('[role="toolbar"] .verbs button').trigger('click')
        expect(send.mock.calls.at(-1)![0]).toMatchObject({type: 'run_bulk_action', verb: 'restart', targets: ['alpha-1']})
        window.dispatchEvent(new KeyboardEvent('keydown', {key: 'Escape'}))
        await nextTick()
        expect(wrapper.find('[role="toolbar"]').exists()).toBe(false)
        await wrapper.get('[data-container="alpha-2"]').trigger('click', {ctrlKey: true})
        expect(wrapper.get('[role="toolbar"]').text()).toContain('1 selected')
        await wrapper.get('button[aria-label="Close selection"]').trigger('click')
        expect(wrapper.find('[role="toolbar"]').exists()).toBe(false)
        wrapper.unmount()
    })

    it('keeps native touch context menus and hover details out of a pending long press', async () => {
        updateSettings({containerFilter: 'all'})
        const {wrapper, send, message} = setup()
        message({type: 'action_menus', v: PROTOCOL_VERSION, disabled: false, sections: MENU_SECTIONS, containers: {'alpha-1': [{id: 'restart', label: 'Restart', section: '', danger: false}]}})
        await nextTick()
        const link = wrapper.get('[data-container="alpha-1"] .list-row-link')
        await link.trigger('pointerdown', {pointerType: 'touch', button: 0})
        await link.trigger('contextmenu')
        await nextTick()
        expect(wrapper.get('button[aria-label="Actions for alpha-1"]').attributes('aria-expanded')).toBe('false')
        await vi.advanceTimersByTimeAsync(600)
        await link.trigger('pointerup')
        await link.trigger('click')
        expect(wrapper.get('[role="toolbar"]').text()).toContain('1 selected')
        expect(send.mock.calls.map(call => call[0].type)).not.toContain('container_details')
        wrapper.unmount()
    })

    it('cancels a departing long press and prunes hidden cards when the filter changes', async () => {
        updateSettings({containerFilter: 'all'})
        const {wrapper, push, message} = setup()
        const view = viewWith('alpha-1', 2)
        const row = view.repos[0]!.containers[0]!
        view.repos[0]!.containers.push({...row, name: 'alpha-2', cells: ['alpha-2']})
        view.filters = {active: {visible: ['alpha-2'], context: []}}
        push(view)
        message({type: 'action_menus', v: PROTOCOL_VERSION, disabled: false})
        await nextTick()
        const card = wrapper.get('[data-container="alpha-1"]')
        await card.get('.list-row-link').trigger('pointerdown', {pointerType: 'touch', button: 0})
        await card.trigger('pointerleave')
        await vi.advanceTimersByTimeAsync(600)
        expect(wrapper.find('[role="toolbar"]').exists()).toBe(false)
        await card.trigger('click', {ctrlKey: true})
        expect(wrapper.get('[role="toolbar"]').text()).toContain('1 selected')
        updateSettings({containerFilter: 'active'})
        await nextTick()
        expect(wrapper.get('[role="toolbar"]').text()).toContain('0 selected')
        wrapper.unmount()
    })

    it("starts the navigation hierarchy at JailBee without duplicate ancestor levels", () => {
        const {wrapper} = setup()
        expect(wrapper.findAll('nav[aria-label="Breadcrumb"] a:not(.logo)')).toHaveLength(0)
        expect(wrapper.get('nav h1').text()).toBe('JailBee')
        wrapper.unmount()
    })
    beforeEach(() => {
        vi.useFakeTimers()
        vi.stubGlobal('innerWidth', 1280)
        vi.stubGlobal('matchMedia', () => ({matches: false, addEventListener() {}, removeEventListener() {}}))
        reloadSettings()
    })
    afterEach(() => {
        updateSettings({displayProfile: "normal"})
        vi.useRealTimers()
    })

    it("reserves the title bar and banner on page turns", async () => {
        updateSettings({displayProfile: "eink", pageStep: 100})
        vi.spyOn(HTMLElement.prototype, "getBoundingClientRect").mockImplementation(function (this: HTMLElement) {
            const bottom = this.classList.contains("title-bar") ? 74 : this.classList.contains("outdated") ? 30 : 0
            return {top: 0, bottom, height: bottom, width: 0, left: 0, right: 0, x: 0, y: 0, toJSON() {}}
        })
        vi.spyOn(window, "innerHeight", "get").mockReturnValue(800)
        vi.spyOn(document.documentElement, "scrollHeight", "get").mockReturnValue(4000)
        const scroll = vi.spyOn(window, "scrollTo").mockImplementation(() => {})
        const banner = document.createElement("aside")
        banner.className = "outdated"
        document.body.append(banner)
        const {wrapper} = setup()
        try {
            await nextTick()
            // E-ink pages turn from the margins too, without page chrome.
            expect(wrapper.findAll(".tap-zone")).toHaveLength(2)
            expect(wrapper.find('nav[aria-label="Pages"]').exists()).toBe(false)
            window.dispatchEvent(new KeyboardEvent("keydown", {key: "m"}))
            expect(scroll).toHaveBeenLastCalledWith(0, 726)
        } finally {
            wrapper.unmount()
            banner.remove()
            vi.restoreAllMocks()
        }
    })

    it("updates an orchestrator family on live snapshots without reloading", async () => {
        const {wrapper, push} = setup()
        const initial = orchestrationView()
        initial.repos[0].containers[0].cells[0] = 'incorrect cell'
        push(initial)
        await nextTick()
        expect(wrapper.get('[data-family="alpha-orch"] .family-heading').text()).toContain('orch')
        expect(wrapper.get('[data-family="alpha-orch"] .family-heading').text()).not.toContain('incorrect cell')
        expect(wrapper.findAll("li.row").map(row => row.attributes("data-container"))).toEqual([
            "alpha-orch", "alpha-task-a", "alpha-task-b",
        ])
        const family = wrapper.get('[data-family="alpha-orch"]')
        expect(family.get('.family-heading').text()).toContain('orchestrator')
        expect(family.get('.family-heading').text()).toContain('2 children')
        expect(family.findAll('li.row').map(row => row.attributes('data-container'))).toEqual(['alpha-orch', 'alpha-task-a', 'alpha-task-b'])
        const next = orchestrationView()
        next.seq = 2
        next.repos[0].containers.pop()
        next.repos[0].containers[0].child_count = 1
        push(next)
        await nextTick()
        expect(family.findAll('li.row').map(row => row.attributes('data-container'))).toEqual(['alpha-orch', 'alpha-task-a'])
        expect(wrapper.text()).not.toContain("task-b")
        expect(family.get('.family-heading').text()).toContain('1 child')
    })

    it("starts with the list and opens settings from the lean menu", async () => {
        updateSettings({containerFilter: "active"})
        const openSettings = vi.fn()
        const {wrapper} = setup(60_000, openSettings)
        await flushPromises()
        expect(wrapper.get('header [aria-label="Container filter: Active"]').text()).toBe("")
        expect(wrapper.find('header [aria-label="Container filter: Active"] .menu-button-dot').exists()).toBe(true)
        expect(wrapper.find(".bar").exists()).toBe(false)
        expect(wrapper.text()).not.toContain("Showing:")
        expect(wrapper.text()).not.toContain("Log out")
        expect(wrapper.find(".filter-marker").exists()).toBe(false)
        await wrapper.get('[aria-label="Quick settings"]').trigger("click")
        expect(wrapper.text()).not.toContain("Log out")
        await wrapper.get('button[title="Settings · F2"]').trigger("click")
        expect(openSettings).toHaveBeenCalledOnce()
        wrapper.unmount()
    })

    it("does not show transcript metadata in the front page menu", async () => {
        const {wrapper} = setup()
        await wrapper.get('[aria-label="Quick settings"]').trigger("click")
        expect(wrapper.get('[role="dialog"]').attributes("aria-label")).toBe("Quick settings")
        expect(wrapper.find('[aria-label="Session"]').exists()).toBe(false)
        wrapper.unmount()
    })

    it("shows every snapshot at once in the normal profile", async () => {
        const {wrapper, push} = setup()
        push(viewWith("alpha-2", 2))
        await nextTick()
        expect(wrapper.text()).toContain("alpha-2")
        expect(wrapper.find("button.refresh").exists()).toBe(false)
    })

    it("e-ink: a new snapshot is not shown until the interval passes", async () => {
        updateSettings({displayProfile: "eink"})
        const {wrapper, push} = setup(60_000)
        expect(wrapper.text()).toContain("alpha-1")
        push(viewWith("alpha-2", 2))
        await nextTick()
        expect(wrapper.text()).not.toContain("alpha-2")

        await vi.advanceTimersByTimeAsync(59_000)
        expect(wrapper.text()).not.toContain("alpha-2")
        await vi.advanceTimersByTimeAsync(1_000)
        expect(wrapper.text()).toContain("alpha-2")
        expect(wrapper.text()).not.toContain("alpha-1")
    })

    it("e-ink: the refresh button shows the latest snapshot on demand", async () => {
        updateSettings({displayProfile: "eink"})
        const {wrapper, push} = setup()
        push(viewWith("alpha-2", 2))
        await nextTick()
        await wrapper.get("button.refresh").trigger("click")
        expect(wrapper.text()).toContain("alpha-2")
    })

    it("e-ink: stops the refresh timer when the profile goes back to normal", async () => {
        updateSettings({displayProfile: "eink"})
        const {wrapper, push} = setup()
        updateSettings({displayProfile: "normal"})
        await nextTick()
        push(viewWith("alpha-3", 3))
        await nextTick()
        expect(wrapper.text()).toContain("alpha-3")
        expect(vi.getTimerCount()).toBe(0)
    })
})


describe("browser container actions", () => {
    it("keeps a submenu open when the pointer moves directly into it", async () => {
        const {wrapper, message, send} = setup()
        document.body.append(wrapper.element)
        const user = userEvent.setup()
        try {
            message({type: "action_menus", v: PROTOCOL_VERSION, disabled: false, sections: MENU_SECTIONS, containers: {
                "alpha-1": [{label: "Snapshots", icon: "snapshot", items: [{id: "opaque-snapshot", label: "Restore snapshot…", section: "", danger: true}]}],
            }})
            await nextTick()
            await user.click(getByRole(document.body, "button", {name: "Actions for alpha-1"}))
            await flushPromises()
            await user.click(getByRole(document.body, "menuitem", {name: "Snapshots"}))
            await flushPromises()
            expect(getByRole(document.body, "menuitem", {name: /Back/})).toBeTruthy()
            expect(document.querySelectorAll('[role="menu"]')).toHaveLength(1)
            await user.click(getByRole(document.body, "menuitem", {name: "Restore snapshot…"}))
            await flushPromises()
            expect(send.mock.calls.map(call => call[0]).find(m => m.type === "run_menu_item"))
                .toMatchObject({item_id: "opaque-snapshot"})
        } finally {
            wrapper.unmount()
            wrapper.element.remove()
        }
    })

    it("opens a picker submenu and sends its opaque extra-action ids", async () => {
        const {wrapper, message, send} = setup()
        message({type: "action_menus", v: PROTOCOL_VERSION, disabled: false, sections: MENU_SECTIONS, containers: {
            "alpha-1": [{label: "Snapshots", icon: "snapshot", items: [{id: "opaque-snapshot", label: "Restore snapshot…", section: "", danger: true}]}],
        }})
        await nextTick()
        await wrapper.get('[aria-label="Actions for alpha-1"]').trigger("click")
        await flushPromises()
        const menuItem = (label: string) => [...document.querySelectorAll<HTMLElement>('[role="menuitem"]')]
            .find(el => el.textContent?.trim() === label)
        const snapshots = menuItem("Snapshots")
        expect(snapshots).toBeDefined()
        snapshots!.click()
        await flushPromises()
        menuItem("Restore snapshot…")!.click()
        await flushPromises()
        const request = send.mock.calls.map(call => call[0]).find(m => m.type === "run_menu_item")
        expect(request.item_id).toBe("opaque-snapshot")
        expect(request.argv).toBeUndefined()
        wrapper.unmount()
    })

    it("renders server choices, sends only their id, and reports its run on the menu button", async () => {
        const {wrapper, message, send} = setup()
        message({type: "action_menus", v: PROTOCOL_VERSION, disabled: false, sections: MENU_SECTIONS, containers: {
            "alpha-1": [{id: "opaque-restart", label: "Restart", section: "", danger: false}],
        }})
        await nextTick()
        await wrapper.get('[aria-label="Actions for alpha-1"]').trigger("click")
        await flushPromises()
        const item = document.querySelector<HTMLElement>('[role="menuitem"]')
            ?? wrapper.find('[role="menuitem"]').element as HTMLElement
        expect(item.textContent).toContain("Restart")
        item.click()
        await flushPromises()
        const request = send.mock.calls.map(call => call[0]).find(m => m.type === "run_menu_item")
        expect(request.item_id).toBe("opaque-restart")
        expect(request.argv).toBeUndefined()
        message({type: "action_started", v: PROTOCOL_VERSION, request_id: request.request_id, entry_id: 123})
        message({type: "action_state", v: PROTOCOL_VERSION, entries: [{entry_id: 123, argv: ["restart", "alpha-1"], target: "alpha-1", origin: "Phone", state: "running", finished: false}]})
        await nextTick()
        const trigger = () => wrapper.get("button.quick-trigger")
        expect(trigger().attributes("aria-label")).toBe("Quick settings, 1 running")
        expect(trigger().find(".menu-button-ring").exists()).toBe(true)
        message({type: "action_state", v: PROTOCOL_VERSION, entries: [{entry_id: 123, argv: ["restart", "alpha-1"], target: "alpha-1", origin: "Phone", state: "done", finished: true, status: 0}]})
        await nextTick()
        expect(trigger().attributes("aria-label")).toBe("Quick settings, 1 finished")
        expect(trigger().find(".menu-button-dot").exists()).toBe(false)
        // No transient toast: the run is reported only on the menu button and in its notifications.
        expect(wrapper.text()).not.toContain("completed")
        message({type: "action_rejected", v: PROTOCOL_VERSION, request_id: request.request_id, reason: "Container is busy"})
        await nextTick()
        expect(trigger().attributes("aria-label")).toBe("Quick settings, 1 failed, 1 finished")
        expect(wrapper.text()).not.toContain("Container is busy")
        message({type: "action_menus", v: PROTOCOL_VERSION, disabled: true})
        await nextTick()
        expect(wrapper.find('[aria-label="Actions for alpha-1"]').exists()).toBe(false)
        expect(trigger().find(".menu-button-dot").exists()).toBe(false)
        expect(trigger().attributes("aria-label")).toBe("Quick settings")
        wrapper.unmount()
    })
})


it("opens actions on desktop right-click without navigating and ignores another tab's refusal", async () => {
    updateSettings({displayProfile: "eink"})
    const {wrapper, message} = setup()
    message({type: "action_menus", v: PROTOCOL_VERSION, disabled: false, sections: MENU_SECTIONS, containers: {
        "alpha-1": [{id: "restart", label: "Restart", section: "", danger: false}],
    }})
    await nextTick()
    await wrapper.get('[data-container="alpha-1"]').trigger("contextmenu")
    await flushPromises()
    expect(document.querySelector('[role="menuitem"]')?.textContent ?? wrapper.find('[role="menuitem"]').text()).toContain("Restart")
    message({type: "action_state", v: PROTOCOL_VERSION, entries: [{entry_id: 42, argv: ["restart"], target: "alpha-1", origin: "Phone", state: "failed", finished: true}]})
    message({type: "action_rejected", v: PROTOCOL_VERSION, request_id: "other-tab", reason: "Do not interrupt"})
    await nextTick()
    expect(wrapper.get("button.quick-trigger").attributes("aria-label")).toBe("Quick settings, 1 failed")
    expect(wrapper.text()).not.toContain("Do not interrupt")
    wrapper.unmount()
    updateSettings({displayProfile: "normal"})
})
