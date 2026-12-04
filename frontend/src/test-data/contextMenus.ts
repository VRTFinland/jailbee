import type {Dashboard} from '../dashboard'
import {PROTOCOL_VERSION, type ActionMenuEntry, type ActionMenuItem, type ActionMenus, type MenuSection} from '../protocol'

export const CONTEXT_MENU_SECTIONS: MenuSection[] = [
    ['Create', 'new'], ['Configure', 'config'], ['Maintenance', 'doctor'], ['Base image', 'base-build'],
    ['System', 'stop-all'], ['Views', 'sessions'], ['Settings', 'settings'],
].map(([label, icon]) => ({path: label!, label: label!, icon: icon!, kind: 'group'}))

/** Representative wire trees: the server, not QuickSettings, declares local views and ancestors. */
export function globalMenuItems(commands = true): ActionMenuEntry[] {
    const item = (id: string, label: string, section: string, view?: ActionMenuItem['view'], hotkey?: string, icon?: string): ActionMenuItem =>
        ({id, label, section, danger: id === 'stop-all', context: 'global', target: '', ...(view ? {view} : {}), ...(hotkey ? {hotkey} : {}), ...(icon ? {icon} : {})})
    return [
        ...(commands ? [item('stop-all', 'Stop all…', 'System', undefined, 's', 'stop-all'), item('resume', 'Resume…', 'System', undefined, 'r', 'resume'),
            item('accounts', 'Accounts', 'Views', 'accounts', 'A', 'accounts'), item('queue', 'Notifications', 'Views', 'notifications', 'Q', 'notifications')] : []),
        item('settings', 'Settings', 'Settings', 'settings', 'F2', 'settings'),
        item('lock', 'Lock now', 'Settings', 'lock', undefined, 'network-strict'),
        item('shortcuts', 'Keyboard shortcuts', 'Settings', 'shortcuts', '?', 'help'),
        ...(commands ? [item('help', 'Help', 'Settings', 'help', 'h', 'help')] : []),
    ]
}

export function repositoryMenuItems(prefix: string, items: ActionMenuEntry[] = [], globals = globalMenuItems()): ActionMenuEntry[] {
    return [
        ...scoped(items, 'repository', `repo:${prefix}`),
        {id: `history-${prefix}`, label: 'Session history', section: '', danger: false, context: 'repository', target: `repo:${prefix}`, view: 'session-history', hotkey: 'v'},
        {label: 'Global', hotkey: '.', context: 'global', items: globals},
    ]
}

function scoped(items: ActionMenuEntry[], context: ActionMenuItem['context'], target: string): ActionMenuEntry[] {
    return items.map(item => 'items' in item ? {...item, context, items: scoped(item.items, context, target)} : {...item, context, target})
}

export function containerMenuItems(name: string, prefix: string, items: ActionMenuEntry[] = [], globals = globalMenuItems()): ActionMenuEntry[] {
    return [...scoped(items, 'container', name),
        {label: 'Repository', hotkey: ',', context: 'repository', items: repositoryMenuItems(prefix, [], globals).filter(item => item.label !== 'Global')},
        {label: 'Global', hotkey: '.', context: 'global', items: globals},
    ]
}

export function sessionMenuItems(name: string, prefix: string, items: ActionMenuEntry[] = [], globals = globalMenuItems(), commands = true): ActionMenuEntry[] {
    const container = containerMenuItems(name, prefix, items, globals)
    return [...container.slice(0, -2),
        {label: 'Session', hotkey: 'S', context: 'session', items: [
            ...(commands ? [
                {id: 'restart-session', label: 'Restart session', section: '', danger: false, context: 'session' as const, target: name, view: 'restart-session' as const, hotkey: 'X'},
                {id: 'close-session', label: 'Close session…', section: '', danger: false, context: 'session' as const, target: name, view: 'close-session' as const, hotkey: 'K'},
            ] : []),
            {id: 'jump', label: 'Jump to…', section: '', danger: false, context: 'session', target: name, view: 'jump', hotkey: 'j', icon: 'list'},
            {id: 'jump-end', label: 'Jump to end', section: '', danger: false, context: 'session', target: name, view: 'jump-end', icon: 'list'},
            {id: 'more-sessions', label: 'More sessions', section: '', danger: false, context: 'session', target: name, view: 'more-sessions', icon: 'sessions'},
        ]},
        ...container.slice(-2),
    ]
}

export function contextMenus({prefix = 'alpha', names = ['box'], commands = true}: {prefix?: string; names?: string[]; commands?: boolean} = {}): ActionMenus {
    const globals = globalMenuItems(commands)
    return {type: 'action_menus', v: PROTOCOL_VERSION, disabled: !commands, sections: CONTEXT_MENU_SECTIONS,
        global_actions: globals, repositories: {[prefix]: repositoryMenuItems(prefix, [], globals)},
        containers: Object.fromEntries(names.map(name => [name, containerMenuItems(name, prefix, [], globals)])),
        sessions: {...Object.fromEntries(names.map(name => [name, sessionMenuItems(name, prefix, [], globals, commands)])),
            [`repo:${prefix}`]: sessionMenuItems('', prefix, [], globals, false)},
    }
}

export function seedContextMenus(dashboard: Dashboard, options: Parameters<typeof contextMenus>[0] = {}): void {
    const message = contextMenus(options)
    Object.assign(dashboard.state, {actionsDisabled: message.disabled, menuSections: message.sections,
        globalActions: message.global_actions, repositoryMenus: message.repositories, actionMenus: message.containers, sessionMenus: message.sessions,
        ownSessionMenus: Object.fromEntries(Object.entries(message.sessions ?? {}).map(([name, entries]) => [name, entries.flatMap(entry => 'items' in entry && entry.context === 'session' ? entry.items : [])]))})
}

/** Keycaps are decorative, not part of a row's accessible label. */
export function menuLabel(element: Element): string {
    const clone = element.cloneNode(true) as Element
    clone.querySelectorAll('kbd, [aria-hidden="true"]').forEach(node => node.remove())
    return clone.textContent?.trim() ?? ''
}
