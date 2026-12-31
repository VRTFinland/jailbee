import {afterEach, describe, expect, it, vi} from "vitest"
import {flushPromises, mount} from "@vue/test-utils"
import {defineComponent, nextTick} from "vue"
import {getAllByRole, getByRole} from "@testing-library/dom"
import userEvent from "@testing-library/user-event"
import Menu from "./Menu.vue"
import Button from "./Button.vue"
import {ICON_PATHS} from "./material-symbols/paths"
import type {MenuEntry} from "./menuTree"

const mounted: ReturnType<typeof mount>[] = []
afterEach(() => {
    mounted.splice(0).forEach(wrapper => wrapper.unmount())
    document.body.innerHTML = ""
    vi.unstubAllGlobals()
})

const ENTRIES: MenuEntry[] = [
    {kind: "group", items: [
        {value: "files", label: "Files", icon: "folder-open"},
        {kind: "submenu", label: "More", icon: "more-horiz", items: [
            {value: "rename", label: "Rename…", icon: "edit"},
            {kind: "submenu", label: "Snapshots", icon: "photo-camera", items: [
                {value: "restore", label: "Restore snapshot…", icon: "history", variant: "danger"},
            ]},
        ]},
    ]},
    {kind: "group", heading: "Git", items: [{value: "pull", label: "Send commits to host", icon: "download"}]},
    {kind: "group", items: [
        {value: "stop", label: "Stop", icon: "stopped"},
        {value: "destroy", label: "Destroy", icon: "delete", variant: "danger"},
        {value: "plain", label: "No icon"},
    ]},
]

async function open(entries: MenuEntry[]) {
    const wrapper = mount(defineComponent({components: {Menu, Button}, data: () => ({entries, chosen: ""}), template: `
        <Menu label="Actions" :items="entries" @select="chosen = $event"><template #trigger><Button>Open</Button></template></Menu>
        <output>{{ chosen }}</output>`}), {attachTo: document.body})
    mounted.push(wrapper)
    await userEvent.setup().click(getByRole(document.body, "button", {name: "Open"}))
    await flushPromises()
    return wrapper
}
const row = (name: string) => getByRole(document.body, "menuitem", {name})
const iconPath = (element: HTMLElement) => element.querySelector("svg path")?.getAttribute("d")

describe("Menu", () => {
    it("draws a leading icon per row, and none for a row without one", async () => {
        await open(ENTRIES)
        expect(iconPath(row("Files"))).toBe(ICON_PATHS["folder-open"])
        expect(row("Files").firstElementChild?.tagName.toLowerCase()).toBe("svg")
        expect(iconPath(row("Destroy"))).toBe(ICON_PATHS.delete)
        expect(row("No icon").querySelector("svg")).toBeNull()
    })

    it('leaves focus where a key moved it while the menu was closing', async () => {
        await open(ENTRIES)
        const elsewhere = document.createElement('button')
        document.body.append(elsewhere)
        row('Files').focus()
        row('Files').dispatchEvent(new KeyboardEvent('keydown', {key: 'Escape', bubbles: true, cancelable: true}))
        await nextTick()
        // The next key arrives before the closed menu has given focus back in a timer.
        elsewhere.focus()
        await new Promise(resolve => setTimeout(resolve, 20))
        expect(document.activeElement).toBe(elsewhere)
        expect(document.querySelector('[role="menu"]')).toBeNull()
    })

    it('returns focus to its trigger after Escape', async () => {
        await open(ENTRIES)
        row('Files').focus()
        await userEvent.setup().keyboard('{Escape}')
        await vi.waitFor(() => expect(document.activeElement).toBe(getByRole(document.body, 'button', {name: 'Open'})))
    })

    it('chooses from the current entries when they are replaced under an open submenu', async () => {
        const entries = (version: string): MenuEntry[] => [{kind: "group", items: [{kind: "submenu", label: "More", items: [
            {kind: "submenu", label: "Snapshots", items: [{value: `restore-${version}`, label: "Restore"}]},
        ]}]}]
        const wrapper = await open(entries("old"))
        const user = userEvent.setup()
        await user.click(getByRole(document.body, "menuitem", {name: "More"}))
        await user.click(getByRole(document.body, "menuitem", {name: "Snapshots"}))
        await wrapper.setData({entries: entries("new")})
        await user.click(getByRole(document.body, "menuitem", {name: "Restore"}))
        expect(wrapper.get("output").text()).toBe("restore-new")
    })

    it('shows an action description without preventing keyboard selection', async () => {
        const wrapper = await open([{value: 'draft', label: 'Save draft', description: 'Visible only to you'}])
        const item = getByRole(document.body, 'menuitem', {name: 'Save draft', description: 'Visible only to you'})
        expect(item.textContent).toContain('Visible only to you')
        item.focus()
        await userEvent.setup().keyboard('{Enter}')
        expect(wrapper.get('output').text()).toBe('draft')
    })

    it("keeps a disabled row single-line with its reason in a tooltip and does not select it", async () => {
        const wrapper = await open([
            {value: "loose", label: "Network: loose", disabled: true, hint: "disabled for remote use: remote.web.network is off"},
            {value: "stop", label: "Stop"},
        ])
        const loose = getByRole(document.body, "menuitem", {name: /^Network: loose/})
        expect(loose.getAttribute("data-disabled")).not.toBeNull()
        expect(loose.querySelector("[data-hint]")).toBeNull()
        expect(loose.getAttribute("title")).toBe("disabled for remote use: remote.web.network is off")
        expect(row("Stop").querySelector("[data-hint]")).toBeNull()
        await userEvent.setup().click(loose)
        expect(wrapper.find("output").text()).toBe("")
    })

    it.each([false, true])("explains unavailable items through the keyboard (quick chips: %s)", async quick => {
        const items = [{value: 'yes', label: 'Allowed'}, {value: 'no', label: 'Refused', disabled: true, hint: 'Not permitted'}]
        const wrapper = await open(quick ? [{kind: 'group', quick: true, items}] : items)
        const {menuFeedback} = await import('../../menuFeedback')
        const user = userEvent.setup()
        row('Allowed').focus()
        await user.keyboard('{ArrowDown}')
        expect(document.activeElement).toBe(row('Refused'))
        expect(row('Refused').getAttribute('aria-disabled')).toBe('true')
        expect(document.getElementById(row('Refused').getAttribute('aria-describedby')!)?.textContent).toBe('Not permitted')
        for (const key of ['{Enter}', ' ']) {
            menuFeedback.value = ''
            await user.keyboard(key)
            expect(menuFeedback.value).toBe('Not permitted')
            expect(wrapper.get('output').text()).toBe('')
            expect(document.querySelector('[role="menu"]')).not.toBeNull()
        }
    })

    it('shows a reason for touch on a fine-pointer device without selecting', async () => {
        vi.stubGlobal('matchMedia', (media: string) => ({media, matches: false, addEventListener() {}, removeEventListener() {}}))
        const wrapper = await open([{value: 'no', label: 'Refused', disabled: true, hint: 'Not permitted'}])
        const {menuFeedback} = await import('../../menuFeedback')
        menuFeedback.value = ''
        const event = new Event('pointerup', {bubbles: true})
        Object.defineProperty(event, 'pointerType', {value: 'touch'})
        row('Refused').dispatchEvent(event)
        expect(menuFeedback.value).toBe('Not permitted')
        expect(wrapper.get('output').text()).toBe('')
    })

    it('shows short quick titles while retaining the full name and pending badge', async () => {
        await open([{kind: 'group', quick: true, items: [{value: 'outbox', label: 'Outbox (3 pending)', shortTitle: 'Outbox', icon: 'folder-open'}]}])
        const chip = row('Outbox (3 pending)')
        expect(chip.getAttribute('title')).toBe('Outbox (3 pending)')
        expect(chip.textContent).toContain('Outbox')
        expect(chip.querySelector('.ui-menu-quick-badge')?.textContent).toBe('3')
    })

    it('shows the full disabled quick chip tooltip', async () => {
        await open([{kind: 'group', quick: true, items: [{value: 'files', label: 'Files', hotkey: 'F', disabled: true, hint: 'Not permitted'}]}])
        expect(row('Files · F').getAttribute('title')).toBe('Files · F — Not permitted')
    })

    it("separates groups with dividers and labels a headed group", async () => {
        await open(ENTRIES)
        const menu = getByRole(document.body, "menu", {name: "Actions"})
        expect(getAllByRole(menu, "separator")).toHaveLength(2)
        expect(menu.querySelector('[role="heading"]')).toBeNull()
        const group = getByRole(menu, 'group', {name: 'Git'})
        const label = document.getElementById(group.getAttribute('aria-labelledby')!)!
        expect(label).not.toBeNull()
        expect(group.contains(label)).toBe(true)
        expect(label.textContent).toBe('Git')
        expect(label.classList.contains('ui-menu-row-heading')).toBe(true)
        expect(label.hasAttribute('aria-level')).toBe(false)
        const order = [...menu.querySelectorAll('[role="separator"], [role="menuitem"], .ui-menu-row-heading')]
            .map(element => element.getAttribute("role") === "separator" ? "|" : element.textContent?.trim())
        expect(order).toEqual(["Files", "More", "|", "Git", "Send commits to host", "|", "Stop", "Destroy", "No icon"])
    })

    it('keeps ancestors visible and moves focus one flyout level at a time', async () => {
        vi.stubGlobal('matchMedia', (media: string) => ({media, matches: media.includes('pointer: fine') && media.includes('min-width'), addEventListener() {}, removeEventListener() {}}))
        await open(ENTRIES)
        const user = userEvent.setup()
        const root = getByRole(document.body, 'menu', {name: 'Actions'})
        const more = getByRole(root, 'menuitem', {name: 'More'})
        more.focus()
        await user.keyboard('{ArrowRight}')
        await flushPromises()
        expect(getByRole(root, 'menuitem', {name: 'Files'})).toBeTruthy()
        expect(document.activeElement).toBe(row('Rename…'))
        row('Snapshots').focus()
        await user.keyboard('{Enter}')
        await flushPromises()
        expect(row('Rename…')).toBeTruthy()
        expect(document.activeElement).toBe(row('Restore snapshot…'))
        await user.keyboard('{ArrowLeft}')
        await flushPromises()
        expect(document.activeElement).toBe(row('Snapshots'))
        expect(document.querySelector('[aria-label="Snapshots"][role="menu"]')).toBeNull()
        await user.keyboard('{Escape}')
        await flushPromises()
        expect(document.activeElement).toBe(more)
        expect(document.querySelector('[aria-label="More"][role="menu"]')).toBeNull()
        await user.keyboard('{Escape}')
        await flushPromises()
        expect(root.isConnected).toBe(false)
    })

    it('keeps an open flyout when hovering a plain sibling', async () => {
        vi.stubGlobal('matchMedia', (media: string) => ({media, matches: media.includes('pointer: fine'), addEventListener() {}, removeEventListener() {}}))
        await open(ENTRIES)
        const user = userEvent.setup()
        await user.click(row('More'))
        await user.hover(row('Files'))
        await new Promise(resolve => setTimeout(resolve, 250))
        await flushPromises()
        expect(getByRole(document.body, 'menu', {name: 'More'})).toBeTruthy()
    })

    it("opens a submenu inside a submenu and selects its danger-styled row", async () => {
        const wrapper = await open(ENTRIES)
        const user = userEvent.setup()
        expect(iconPath(row("More"))).toBe(ICON_PATHS["more-horiz"])
        await user.click(row("More"))
        await flushPromises()
        await user.click(row("Snapshots"))
        await flushPromises()
        expect(row("Back").textContent?.trim()).toBe('Actions / More / Snapshots')
        const restore = row("Restore snapshot…")
        expect(restore.getAttribute("data-variant")).toBe("danger")
        expect(document.querySelector('[role="menuitem"][data-submenu="More"]')).toBeNull()
        await user.click(restore)
        await flushPromises()
        expect(wrapper.get("output").text()).toBe("restore")
    })

    it("shows case-sensitive keycaps and owns letters, arrows, Enter and Escape", async () => {
        const wrapper = await open([
            {value: 'disabled', label: 'Refused', hotkey: 'x', disabled: true, hint: 'Not permitted'},
            {kind: 'submenu', label: 'Repository', hotkey: ',', items: [
                {value: 'new', label: 'New container', hotkey: 'n'},
                {value: 'rename', label: 'Rename', hotkey: 'R'},
            ]},
        ])
        const user = userEvent.setup()
        expect(row('Repository').querySelector('kbd')?.textContent).toBe(',')
        await user.keyboard('x')
        expect(wrapper.get('output').text()).toBe('')
        await user.keyboard(',')
        await flushPromises()
        expect(row('New container')).toBeTruthy()
        await user.keyboard('r')
        expect(wrapper.get('output').text()).toBe('')
        await user.keyboard('{Escape}')
        await flushPromises()
        expect(row('Repository')).toBeTruthy()
        await user.keyboard(',')
        await flushPromises()
        row('New container').focus()
        await user.keyboard('{ArrowDown}{Enter}')
        await flushPromises()
        expect(wrapper.get('output').text()).toBe('rename')
        expect(document.querySelector('[role="menu"]')).toBeNull()
    })

    it.each(['input', 'textarea'])('does not consume hotkeys typed in a focused %s', async tag => {
        const wrapper = await open([{value: 'run', label: 'Run', hotkey: 'x'}])
        const input = document.createElement(tag)
        getByRole(document.body, 'menu', {name: 'Actions'}).append(input)
        input.focus()
        const event = new KeyboardEvent('keydown', {key: 'x', bubbles: true, cancelable: true})
        input.dispatchEvent(event)
        expect(event.defaultPrevented).toBe(false)
        expect(wrapper.get('output').text()).toBe('')
    })

    it('does not consume a disabled row hotkey', async () => {
        await open([{value: 'no', label: 'Refused', hotkey: 'x', disabled: true}])
        const event = new KeyboardEvent('keydown', {key: 'x', bubbles: true, cancelable: true})
        getByRole(document.body, 'menu', {name: 'Actions'}).dispatchEvent(event)
        expect(event.defaultPrevented).toBe(false)
    })

    it("keeps a flat item list flat", async () => {
        await open([{value: "a", label: "Alpha"}, {value: "b", label: "Beta", variant: "danger"}])
        const menu = getByRole(document.body, "menu", {name: "Actions"})
        expect(menu.querySelectorAll('[role="separator"]')).toHaveLength(0)
        expect(row("Beta").getAttribute("data-variant")).toBe("danger")
    })
})
