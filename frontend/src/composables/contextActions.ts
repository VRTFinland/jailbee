import {inject, ref} from 'vue'
import {useRouter} from 'vue-router'
import {useDashboard} from '../dashboard'
import {useContainerViews} from './containerViews'
import {useAgentSessionStart} from './useAgentSessionStart'
import {sessionLock} from '../sessionLock'
import type {ActionMenuEntry, ActionMenuItem} from '../protocol'

export function containerActions(entries: readonly ActionMenuEntry[], includeAncestors = false): ActionMenuEntry[] {
    return includeAncestors ? [...entries] : entries.filter(item => item.section !== "Ancestors")
}

/** Browser-only availability applies to every level of the server's context tree. */
export function presentContextActions(entries: readonly ActionMenuEntry[]): ActionMenuEntry[] {
    const hasLock = sessionLock.state.available && (sessionLock.state.status?.state ?? 'none') !== 'none'
    return entries.flatMap<ActionMenuEntry>(entry => {
        if ('items' in entry) {
            const items = presentContextActions(entry.items)
            return items.length || entry.child_containers?.length ? [{...entry, items}] : []
        }
        return entry.view === 'lock' && !hasLock ? [] : [entry]
    })
}

// Repository menus already carry this label and scope on every surface.
export function isNewContainerAction(item: ActionMenuItem): boolean {
    return item.context === 'repository' && item.label === 'New container…'
}

/** Dispatch browser views identically from a card, repository or page menu. */
export function useContextActions() {
    const dashboard = useDashboard(), router = useRouter()
    const {openView} = useContainerViews()
    const restartTarget = ref('')
    const {restart} = useAgentSessionStart(() => restartTarget.value)
    const settings = inject<(origin: HTMLElement | null) => void>('open-settings', () => {})
    const shortcuts = inject<(origin: HTMLElement | null) => void>('open-shortcuts', () => {})
    const egress = ref(''), orchestration = ref(''), outbox = ref(''), outboxOpen = ref(false), mounts = ref(''), mountsOpen = ref(false), accounts = ref(false), help = ref(false)
    const newContainer = ref('')
    const openMounts = inject<(name: string) => void>('open-mounts', name => {
        mounts.value = name
        mountsOpen.value = true
    })
    function select(item: ActionMenuItem, container = '') {
        if (item.disabled) { if (dashboard) dashboard.reportActionNotice(item.reason || 'This action is unavailable.'); return }
        const target = item.target || container
        if (item.view === 'restart-session' || item.view === 'restart-as') {
            if (!target) { if (dashboard) dashboard.reportActionNotice('The container is unavailable; refresh and try again.'); return }
            const route = router.currentRoute.value
            const sessionId = route.params.sessionId
            const currentContainer = dashboard?.state.view?.repos
                .find(repo => repo.prefix === route.params.prefix)?.containers
                .find(row => row.name === target && row.card?.sessions.some(session =>
                    session.session_id === sessionId && session.agent === route.params.agent))
            restartTarget.value = target
            void restart(currentContainer && typeof sessionId === 'string' ? {sessionId, choose: item.view === 'restart-as'} : {menuId: item.id, label: item.label})
        }
        else if (isNewContainerAction(item)) newContainer.value = target.replace(/^repo:/, '')
        else if (item.view === 'egress') egress.value = target
        else if (item.view === 'orchestration') orchestration.value = target
        // The Outbox dialog takes a container name or a bare repository prefix.
        // Its name outlives the close, so the dialog's close intent names it.
        else if (item.view === 'outbox') { outbox.value = target.replace(/^repo:/, ''); outboxOpen.value = true }
        else if (item.view === 'mounts') openMounts(target)
        else if (item.view === 'accounts') accounts.value = true
        else if (item.view === 'help') help.value = true
        else if (item.view === 'notifications' && dashboard) dashboard.openNotifications()
        else if (item.view === 'settings') settings(document.activeElement as HTMLElement)
        else if (item.view === 'shortcuts') shortcuts(document.activeElement as HTMLElement)
        else if (item.view === 'lock') void sessionLock.lockNow()
        else if (item.view === 'session-history') void router.push({name: 'repo-sessions', params: {prefix: target.replace(/^repo:/, '')}})
        else if (!openView(container, item)) dashboard?.runMenuItem(item.id)
    }
    function helpShortcuts() {
        help.value = false
        shortcuts(document.activeElement as HTMLElement | null)
    }
    return {select, newContainer, egress, orchestration, outbox, outboxOpen, mounts, mountsOpen, openMounts, accounts, help, helpShortcuts}
}
