import {mount} from "@vue/test-utils"
import {expect, it, vi} from "vitest"
import {menuFeedback} from "../menuFeedback"
import MenuRowList from "./MenuRowList.vue"

it("reserves matching key and chevron slots for items and submenus", () => {
    const wrapper = mount(MenuRowList, {props: {rows: [
        {kind: "item", label: "Run", divider: false, entry: {kind: "item", value: "run", label: "Run", hotkey: "r"}},
        {kind: "submenu", label: "Tools", divider: false, entry: {kind: "submenu", label: "Tools", hotkey: "t", items: []}},
    ]}})
    const rows = wrapper.findAll("button")
    expect(rows).toHaveLength(2)
    for (const row of rows) {
        expect(row.find(".ui-menu-label").exists()).toBe(true)
        expect(row.find(".ui-menu-key kbd").exists()).toBe(true)
        expect(row.find(".ui-menu-chevron").exists()).toBe(true)
    }
    expect(rows[0]!.find(".ui-menu-chevron svg").exists()).toBe(false)
    expect(rows[1]!.find(".ui-menu-chevron svg").exists()).toBe(true)
})


it('explains unavailable rows and chips on touch without selecting them', async () => {
    vi.useFakeTimers()
    const wrapper = mount(MenuRowList, {props: {rows: [
        {kind: 'quick', label: 'Quick actions', divider: false, items: [{value: 'files', label: 'Files', disabled: true, hint: 'Files unavailable'}]},
        {kind: 'item', label: 'Stop', divider: false, entry: {value: 'stop', label: 'Stop', disabled: true, hint: 'Stop unavailable'}},
    ]}})
    try {
        for (const [selector, reason] of [['button[aria-label="Files"]', 'Files unavailable'], ['button[title="Stop unavailable"]', 'Stop unavailable']]) {
            await wrapper.get(selector!).trigger('pointerup', {pointerType: 'touch'})
            expect(menuFeedback.value).toBe(reason)
            expect(wrapper.emitted('select')).toBeUndefined()
        }
        // The rendered toast owns expiration; a menu row only publishes the reason.
        menuFeedback.value = ''
    } finally { wrapper.unmount(); vi.useRealTimers(); vi.unstubAllGlobals() }
})

it("renders quick actions together and emits their opaque id", async () => {
    const wrapper = mount(MenuRowList, {props: {rows: [
        {kind: "quick", label: "Quick actions", divider: false, items: [
            {value: "files-id", label: "Files", shortTitle: "Files", icon: "folder-open", hotkey: "F"},
            {value: "outbox-id", label: "Outbox (3 pending)", shortTitle: "Outbox", icon: "outbox"},
        ]},
    ]}})
    expect(wrapper.get('[role="group"]').text()).toBe("FilesOutbox3")
    expect(wrapper.get('button[aria-label="Outbox (3 pending)"]').attributes('title')).toBe('Outbox (3 pending)')
    expect(wrapper.get('button[aria-label="Files · F"]').attributes('title')).toBe('Files · F')
    expect(wrapper.find('button[aria-label="Files · F"] kbd').exists()).toBe(false)
    await wrapper.get('button[aria-label="Files · F"]').trigger("click")
    expect(wrapper.emitted("select")).toEqual([["files-id"]])
})
