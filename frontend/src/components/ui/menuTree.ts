// The menu primitive's entry tree, and its construction from server menus.
//
// The server owns grouping: each item names a slash-separated `section` path
// and `ActionMenus.sections` describes each path (label, icon key, group or
// submenu). This module only interprets that data, so regrouping a menu is a
// server change. Icon keys map to bundled symbols through `menu-icons.json`;
// an unknown key renders without an icon.
import type {ActionMenuEntry, ActionMenuGroup, ActionMenuItem, MenuSection} from "../../protocol"
import {settings} from "../../settings"
import {ICON_PATHS, type IconName} from "./material-symbols/paths"
import MENU_ICONS from "./menu-icons.json"

export type {MenuSection}

export interface MenuItem {kind?: "item"; value: string; label: string; description?: string; shortTitle?: string; hotkey?: string; disabled?: boolean; /** Why it is disabled, shown as a tooltip. */ hint?: string; variant?: "danger"; icon?: IconName}
export interface MenuSubmenu {kind: "submenu"; label: string; hotkey?: string; icon?: IconName; items: MenuEntry[]; childContainers?: string[]; containerName?: string}
/** Rows drawn together; dividers separate a group from its neighbours. */
export interface MenuGroup {kind: "group"; heading?: string; quick?: boolean; selected?: string; items: MenuEntry[]}
export type MenuEntry = MenuItem | MenuSubmenu | MenuGroup

const ICONS: Record<string, string> = MENU_ICONS

export function menuIcon(key: string | undefined): IconName | undefined {
    const name = key !== undefined && Object.hasOwn(ICONS, key) ? ICONS[key] : undefined
    return name !== undefined && Object.hasOwn(ICON_PATHS, name) ? name as IconName : undefined
}

const isGroup = (entry: ActionMenuEntry): entry is ActionMenuGroup => "items" in entry

/** The action leaves of a server menu, each group's leaves in place of the group. */
export function flatMenuItems(entries: readonly ActionMenuEntry[]): ActionMenuItem[] {
    return entries.flatMap(entry => isGroup(entry) ? flatMenuItems(entry.items) : [entry])
}

function leafEntry(member: ActionMenuItem): MenuItem {
    return {value: member.id, label: member.label, ...(member.short_title ? {shortTitle: member.short_title} : {}), ...(member.hotkey ? {hotkey: member.hotkey} : {}), icon: menuIcon(member.icon), variant: member.danger ? "danger" : undefined, ...(member.disabled ? {disabled: true, ...(member.reason ? {hint: member.reason} : {})} : {})}
}

/**
 * The menu tree of a server menu: a group is a submenu of its leaves, placed
 * in its `section` like a leaf (the top level when it names none); sectioned
 * leaves around it keep the section tree.
 */
export function actionMenuEntries(items: readonly ActionMenuEntry[], sections: MenuSection[] = [], hideUnavailable = settings.hideUnavailableMenuItems): MenuEntry[] {
    if (hideUnavailable) {
        const filter = (entries: readonly ActionMenuEntry[]): ActionMenuEntry[] => entries.flatMap<ActionMenuEntry>(entry => {
            if (!isGroup(entry)) return entry.disabled ? [] : [entry]
            const children = filter(entry.items)
            return children.length || entry.child_containers?.length ? [{...entry, items: children}] : []
        })
        items = filter(items)
    }
    const specs = new Map(sections.map(section => [section.path, section]))
    function level(members: readonly ActionMenuEntry[], prefix: string): MenuEntry[] {
        const entries: (MenuEntry | {path: string; members: ActionMenuEntry[]})[] = []
        const buckets = new Map<string, ActionMenuEntry[]>()
        for (const member of members) {
            const section = member.section ?? ""
            if (section === prefix) {
                entries.push(isGroup(member)
                    ? {kind: "submenu", label: member.label, ...(member.hotkey ? {hotkey: member.hotkey} : {}), icon: menuIcon(member.icon), items: level(member.items, ""), ...(member.child_containers ? {childContainers: member.child_containers} : {})}
                    : leafEntry(member))
                continue
            }
            const rest = prefix ? section.slice(prefix.length + 1) : section
            const path = prefix ? `${prefix}/${rest.split("/")[0]}` : rest.split("/")[0]!
            if (!buckets.has(path)) {
                buckets.set(path, [])
                entries.push({path, members: buckets.get(path)!})
            }
            buckets.get(path)!.push(member)
        }
        const built: MenuEntry[] = entries.map(entry => {
            if (!("path" in entry)) return entry
            const spec = specs.get(entry.path)
            const label = spec?.label ?? entry.path.split("/").at(-1)!
            const children = level(entry.members, entry.path)
            return spec?.kind === "group"
                ? {kind: "group", ...(label ? {heading: label} : {}), ...(entry.path === "Quick" ? {quick: true} : {}), items: children}
                : {kind: "submenu", label, icon: menuIcon(spec?.icon), items: children}
        })
        // Where a level has groups, wrap the rows between them so dividers fall
        // only between blocks (a run of submenus reads as one block).
        if (!built.some(entry => entry.kind === "group")) return built
        const wrapped: MenuEntry[] = []
        let run: MenuGroup | null = null
        for (const entry of built) {
            if (entry.kind === "group") {
                wrapped.push(entry)
                run = null
            } else if (run) run.items.push(entry)
            else wrapped.push(run = {kind: "group", items: [entry]})
        }
        return wrapped
    }
    return level(items, "")
}

/** One row of a menu drawn as a flat list (a drill-in panel rather than popups). */
export type FlatMenuRow =
    | {kind: "quick"; label: string; divider: boolean; items: MenuItem[]}
    | {kind: "heading"; label: string; divider: boolean}
    | {kind: "item"; label: string; divider: boolean; entry: MenuItem}
    | {kind: "submenu"; label: string; divider: boolean; entry: MenuSubmenu}

/** `entries` as flat rows; `divider` marks a row drawn after a divider, where `Menu` puts one. */
export function menuRows(entries: MenuEntry[]): FlatMenuRow[] {
    const rows: FlatMenuRow[] = []
    function walk(level: MenuEntry[], divider: boolean) {
        level.forEach((entry, index) => {
            let pending = (index === 0 && divider) || (index > 0 && (entry.kind === "group" || level[index - 1]!.kind === "group"))
            if (entry.kind === "group") {
                if (entry.quick) {
                    rows.push({kind: "quick", label: "Quick actions", divider: pending, items: entry.items.filter((item): item is MenuItem => !item.kind || item.kind === "item")})
                    return
                }
                if (entry.heading) {
                    rows.push({kind: "heading", label: entry.heading, divider: pending})
                    pending = false
                }
                walk(entry.items, pending)
            } else if (entry.kind === "submenu") rows.push({kind: "submenu", label: entry.label, divider: pending, entry})
            else rows.push({kind: "item", label: entry.label, divider: pending, entry})
        })
    }
    walk(entries, false)
    return rows
}

const LIFECYCLE_ICONS = new Set(["start", "restart", "stop", "destroy"])

/**
 * What a container's status chip opens (#208): its Lifecycle group's leaves, plus
 * any lifecycle leaf the terminal's tree keeps at the top level (the contextual
 * Start of a stopped container, or a lone Destroy, where no group is made).
 * Empty when the menu has none, e.g. every command is disabled.
 */
export function lifecycleEntries(items: readonly ActionMenuEntry[], hideUnavailable = settings.hideUnavailableMenuItems): MenuItem[] {
    const group = items.find((entry): entry is ActionMenuGroup => isGroup(entry) && entry.label === "Lifecycle")
    const top = items.filter((entry): entry is ActionMenuItem => !isGroup(entry) && entry.icon !== undefined && LIFECYCLE_ICONS.has(entry.icon))
    return [...top, ...flatMenuItems(group?.items ?? [])]
        .filter(item => !hideUnavailable || !item.disabled).map(leafEntry)
}

const allEntries = (entries: readonly MenuEntry[]): MenuEntry[] => entries.flatMap(entry => entry.kind === "group" ? allEntries(entry.items) : [entry])

/**
 * The rows of an open submenu as the menu is now. A refresh gives server items
 * new ids, and the entry a submenu was opened with keeps the old ones, which
 * no longer choose anything. A submenu that is gone keeps its own rows.
 */
export function currentItems(path: readonly MenuSubmenu[], root: MenuEntry[], containerItems: (name: string) => MenuEntry[] = () => []): MenuEntry[] {
    let items = root
    for (const opened of path) {
        items = opened.containerName ? containerItems(opened.containerName)
            : allEntries(items).find((entry): entry is MenuSubmenu => entry.kind === "submenu" && entry.label === opened.label)?.items ?? opened.items
    }
    return items
}
