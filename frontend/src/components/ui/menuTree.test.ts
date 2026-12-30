import {describe, expect, it} from "vitest"
import {ICON_PATHS} from "./material-symbols/paths"
import MENU_ICONS from "./menu-icons.json"
import {actionMenuEntries, currentItems, flatMenuItems, lifecycleEntries, menuIcon, menuRows, type MenuEntry, type MenuSection, type MenuSubmenu} from "./menuTree"
import type {ActionMenuEntry, ActionMenuItem} from "../../protocol"

const item = (id: string, section: string, icon?: string, danger = false): ActionMenuItem =>
    ({id, label: id, section, danger, ...(icon ? {icon} : {})})

const SECTIONS: MenuSection[] = [
    {path: "Git", label: "Git", icon: "git", kind: "group"},
    {path: "Extras", label: "Extras", icon: "settings", kind: "submenu"},
    {path: "Extras/Snapshots", label: "Snapshots", icon: "snapshot", kind: "submenu"},
    {path: "Lifecycle", label: "Lifecycle", icon: "lifecycle", kind: "group"},
]

describe("menu icon keys", () => {
    it("map every committed key to a bundled symbol", () => {
        for (const [key, name] of Object.entries(MENU_ICONS)) expect(ICON_PATHS, key).toHaveProperty(name)
    })

    it("resolve known keys and leave unknown or missing keys without an icon", () => {
        expect(menuIcon("destroy")).toBe("delete")
        expect(menuIcon("git-update")).toBe("sync")
        expect(menuIcon("no-such-key")).toBeUndefined()
        expect(menuIcon(undefined)).toBeUndefined()
        expect(menuIcon("toString")).toBeUndefined()
    })
})

it("carries the server quick title alongside the full label", () => {
    const entries = actionMenuEntries([{...item('outbox', 'Quick'), label: 'Outbox (3 pending)', short_title: 'Outbox'}], [{path: 'Quick', label: '', icon: '', kind: 'group'}])
    expect(menuRows(entries)[0]).toMatchObject({kind: 'quick', items: [{label: 'Outbox (3 pending)', shortTitle: 'Outbox'}]})
})

describe("disabled leaves", () => {
    it("carry the server's reason as a hint, and only when disabled", () => {
        const refused: ActionMenuItem = {...item("loose", ""), disabled: true, reason: "disabled for remote use: remote.web.network is off"}
        const plain = item("stop", "")
        const [first, second, odd] = actionMenuEntries([refused, plain, {...item("odd", ""), reason: "ignored"}]) as {value: string; disabled?: boolean; hint?: string}[]
        expect(first).toMatchObject({value: "loose", disabled: true, hint: "disabled for remote use: remote.web.network is off"})
        expect(second!.disabled).toBeUndefined()
        expect(second!.hint).toBeUndefined()
        expect(odd!.hint).toBeUndefined()
    })
})

describe("actionMenuEntries", () => {
    it("hides disabled leaves and removes empty nested groups when requested", () => {
        const entries = actionMenuEntries([
            {...item("hidden", "Git"), disabled: true},
            {label: "Empty", items: [{...item("disabled", ""), disabled: true}]},
            {label: "Mixed", items: [{...item("no", ""), disabled: true}, item("yes", "")]},
        ], SECTIONS, true)
        expect(entries).toEqual([{kind: "submenu", label: "Mixed", icon: undefined, items: [
            {value: "yes", label: "yes", icon: undefined, variant: undefined},
        ]}])
    })

    it("builds groups, nested submenus and runs from section descriptors in first-appearance order", () => {
        const entries = actionMenuEntries([
            item("outbox", "Extras", "outbox"),
            item("pull", "Git", "git-pull"),
            item("list", "Extras/Snapshots", "list"),
            item("restore", "Extras/Snapshots", "restore", true),
            item("restart", "Lifecycle", "restart"),
            item("odd", "Lifecycle", "no-such-key"),
        ], SECTIONS)
        expect(entries).toEqual([
            {kind: "group", items: [
                {kind: "submenu", label: "Extras", icon: "settings", items: [
                    {value: "outbox", label: "outbox", icon: "outbox", variant: undefined},
                    {kind: "submenu", label: "Snapshots", icon: "photo-camera", items: [
                        {value: "list", label: "list", icon: "all", variant: undefined},
                        {value: "restore", label: "restore", icon: "history", variant: "danger"},
                    ]},
                ]},
            ]},
            {kind: "group", heading: "Git", items: [{value: "pull", label: "pull", icon: "download", variant: undefined}]},
            {kind: "group", heading: "Lifecycle", items: [
                {value: "restart", label: "restart", icon: "restart", variant: undefined},
                {value: "odd", label: "odd", icon: undefined, variant: undefined},
            ]},
        ])
    })

    it("keeps unsectioned items flat and falls back to a submenu for an undescribed section", () => {
        expect(actionMenuEntries([item("new", "", "new"), item("doctor", "", "doctor")])).toEqual([
            {value: "new", label: "new", icon: "add", variant: undefined},
            {value: "doctor", label: "doctor", icon: "stethoscope", variant: undefined},
        ])
        expect(actionMenuEntries([item("x", "Extra")])).toEqual([
            {kind: "submenu", label: "Extra", icon: undefined, items: [{value: "x", label: "x", icon: undefined, variant: undefined}]},
        ])
    })

    it("draws a server group as a submenu of its leaves, keeping their icons, among ungrouped leaves", () => {
        const entries = actionMenuEntries([
            item("files", "", "files"),
            {label: "Git", icon: "git", items: [item("pull", "", "git-pull"), item("diff", "", "git-diff", false)]},
            {label: "Network", items: [item("egress", "")]},
            item("restart", "", "restart"),
        ])
        expect(entries).toEqual([
            {value: "files", label: "files", icon: "folder-open", variant: undefined},
            {kind: "submenu", label: "Git", icon: menuIcon("git"), items: [
                {value: "pull", label: "pull", icon: "download", variant: undefined},
                {value: "diff", label: "diff", icon: menuIcon("git-diff"), variant: undefined},
            ]},
            {kind: "submenu", label: "Network", icon: undefined, items: [{value: "egress", label: "egress", icon: undefined, variant: undefined}]},
            {value: "restart", label: "restart", icon: "restart", variant: undefined},
        ])
    })

    it("places a server group that names a section among that section's leaves", () => {
        const sections: MenuSection[] = [
            {path: "Repository", label: "", icon: "new", kind: "group"},
            {path: "Repository/Create", label: "", icon: "new", kind: "group"},
            {path: "Repository/Configure", label: "", icon: "config", kind: "group"},
        ]
        const entries = actionMenuEntries([
            item("new", "Repository/Create", "new"),
            {label: "Network", icon: "network", section: "Repository/Configure", items: [item("egress", "", "egress")]},
            item("agent", "Repository/Configure", "agent"),
        ], sections)
        expect(entries).toEqual([{kind: "group", items: [
            {kind: "group", items: [{value: "new", label: "new", icon: "add", variant: undefined}]},
            {kind: "group", items: [
                {kind: "submenu", label: "Network", icon: menuIcon("network"), items: [{value: "egress", label: "egress", icon: menuIcon("egress"), variant: undefined}]},
                {value: "agent", label: "agent", icon: menuIcon("agent"), variant: undefined},
            ]},
        ]}])
    })

    it("flattens grouped items to the leaves a selection can resolve", () => {
        const leaves = flatMenuItems([item("a", ""), {label: "Git", items: [item("b", ""), item("c", "")]}])
        expect(leaves.map(leaf => leaf.id)).toEqual(["a", "b", "c"])
    })

    it("carries a disabled item through as a disabled row", () => {
        const entries = actionMenuEntries([{...item("files", "Open", "files"), disabled: true}, item("sessions", "Open", "sessions")],
            [{path: "Open", label: "", icon: "files", kind: "group"}])
        expect(entries).toEqual([{kind: "group", items: [
            {value: "files", label: "files", icon: "folder-open", variant: undefined, disabled: true},
            {value: "sessions", label: "sessions", icon: "chat", variant: undefined},
        ]}])
    })
})

describe("menuRows", () => {
    it("flattens a tree into rows with a divider where the menu draws one, headings and submenu rows", () => {
        const tree: MenuEntry[] = [
            {kind: "group", heading: "Git", items: [{value: "pull", label: "Pull"}, {value: "push", label: "Push"}]},
            {kind: "group", items: [{kind: "submenu", label: "More", items: [{value: "x", label: "X"}]}, {value: "solo", label: "Solo"}]},
            {kind: "group", items: [{kind: "group", items: [{value: "a", label: "A"}]}, {kind: "group", items: [{value: "b", label: "B", variant: "danger"}]}]},
        ]
        expect(menuRows(tree).map(row => [row.kind, row.label, row.divider])).toEqual([
            ["heading", "Git", false],
            ["item", "Pull", false],
            ["item", "Push", false],
            ["submenu", "More", true],
            ["item", "Solo", false],
            ["item", "A", true],
            ["item", "B", true],
        ])
        const b = menuRows(tree).at(-1)!
        expect(b.kind === "item" && b.entry.variant).toBe("danger")
    })

    it("puts a divider before a row that follows a group, and none before the first row", () => {
        const tree: MenuEntry[] = [{value: "first", label: "First"}, {kind: "group", heading: "G", items: [{value: "g", label: "In"}]}, {value: "after", label: "After"}]
        expect(menuRows(tree).map(row => [row.label, row.divider])).toEqual([["First", false], ["G", true], ["In", false], ["After", true]])
    })
})

describe("lifecycleEntries", () => {
    const leaf = (id: string, icon?: string): ActionMenuItem => ({id, label: id, section: "", danger: false, ...(icon ? {icon} : {})})

    it("lists the contextual Start first, then the Lifecycle group's leaves", () => {
        const entries = lifecycleEntries([leaf("sessions"), leaf("start", "start"), {label: "Network", items: [leaf("strict", "network")]}, {label: "Lifecycle", icon: "lifecycle", items: [leaf("restart-with", "restart"), leaf("destroy", "destroy")]}])
        expect(entries.map(entry => entry.value)).toEqual(["start", "restart-with", "destroy"])
    })

    it("applies the hide preference to top-level and grouped lifecycle leaves", () => {
        const items: ActionMenuEntry[] = [
            {...leaf('start', 'start'), disabled: true},
            {label: 'Lifecycle', items: [{...leaf('restart', 'restart'), disabled: true}, leaf('destroy', 'destroy')]},
        ]
        expect(lifecycleEntries(items, false).map(entry => entry.value)).toEqual(['start', 'restart', 'destroy'])
        expect(lifecycleEntries(items, true).map(entry => entry.value)).toEqual(['destroy'])
    })

    it("offers a lone ungrouped lifecycle leaf and ignores other leaves", () => {
        expect(lifecycleEntries([leaf("sessions"), leaf("destroy", "destroy")]).map(entry => entry.value)).toEqual(["destroy"])
    })

    it("is empty when the menu has no lifecycle leaf", () => {
        expect(lifecycleEntries([leaf("sessions"), {label: "Network", items: [leaf("strict", "network")]}])).toEqual([])
    })
})

describe("the rows of an open submenu", () => {
    const more = (id: string): MenuSubmenu => ({kind: "submenu", label: "More", items: [{value: id, label: "Restore"}]})
    const child: MenuSubmenu = {kind: "submenu", label: "task", items: [], containerName: "work-task"}

    it("follow the menu, also inside a child container's own menu", () => {
        expect(currentItems([], [more("new")])).toEqual([more("new")])
        expect(currentItems([more("old")], [{kind: "group", items: [more("new")]}])).toEqual(more("new").items)
        expect(currentItems([child, more("old")], [more("parent")], name => name === "work-task" ? [more("new")] : [])).toEqual(more("new").items)
    })

    it("stay as they were when the submenu is gone", () => {
        expect(currentItems([more("old")], [])).toEqual(more("old").items)
    })
})
