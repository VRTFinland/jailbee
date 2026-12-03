import {mount} from "@vue/test-utils"
import {expect, it} from "vitest"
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


it("renders quick actions together and emits their opaque id", async () => {
    const wrapper = mount(MenuRowList, {props: {rows: [
        {kind: "quick", label: "Quick actions", divider: false, items: [
            {value: "files-id", label: "Files", icon: "folder-open", hotkey: "F"},
            {value: "outbox-id", label: "Outbox (3 pending)", icon: "outbox"},
        ]},
    ]}})
    expect(wrapper.get('[role="group"]').text()).toBe("3")
    expect(wrapper.get('button[aria-label="Files · F"]').attributes('title')).toBe('Files · F')
    expect(wrapper.find('button[aria-label="Files · F"] kbd').exists()).toBe(false)
    await wrapper.get('button[aria-label="Files · F"]').trigger("click")
    expect(wrapper.emitted("select")).toEqual([["files-id"]])
})
