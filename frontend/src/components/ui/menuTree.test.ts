import {describe, expect, it} from "vitest"
import {ICON_PATHS} from "./material-symbols/paths"
import MENU_ICONS from "./menu-icons.json"
import {actionMenuEntries, menuIcon, type MenuSection} from "./menuTree"
import type {ActionMenuItem} from "../../protocol"

const item = (id: string, section: string, icon?: string, danger = false): ActionMenuItem =>
    ({id, label: id, section, danger, ...(icon ? {icon} : {})})

const SECTIONS: MenuSection[] = [
    {path: "Git", label: "Git", icon: "git", kind: "group"},
    {path: "More", label: "More", icon: "more", kind: "submenu"},
    {path: "More/Snapshots", label: "Snapshots", icon: "snapshot", kind: "submenu"},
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

describe("actionMenuEntries", () => {
    it("builds groups, nested submenus and runs from section descriptors in first-appearance order", () => {
        const entries = actionMenuEntries([
            item("outbox", "More", "outbox"),
            item("pull", "Git", "git-pull"),
            item("list", "More/Snapshots", "list"),
            item("restore", "More/Snapshots", "restore", true),
            item("restart", "Lifecycle", "restart"),
            item("odd", "Lifecycle", "no-such-key"),
        ], SECTIONS)
        expect(entries).toEqual([
            {kind: "group", items: [
                {kind: "submenu", label: "More", icon: "more-horiz", items: [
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

    it("carries a disabled item through as a disabled row", () => {
        const entries = actionMenuEntries([{...item("files", "Open", "files"), disabled: true}, item("sessions", "Open", "sessions")],
            [{path: "Open", label: "", icon: "files", kind: "group"}])
        expect(entries).toEqual([{kind: "group", items: [
            {value: "files", label: "files", icon: "folder-open", variant: undefined, disabled: true},
            {value: "sessions", label: "sessions", icon: "chat", variant: undefined},
        ]}])
    })
})
