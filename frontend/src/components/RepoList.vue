<script setup lang="ts">
import {computed, onBeforeUnmount, onMounted, ref, watch} from "vue"
import SelectionBar from './ui/SelectionBar.vue'
import type {FrontPageView} from "../protocol"
import {settings, updateSettings, type ContainerLayout} from "../settings"
import Button from "./ui/Button.vue"
import ContainerCard from "./ui/ContainerCard.vue"
import ContainerList from "./ContainerList.vue"
import RepoHeading from "./RepoHeading.vue"
import type {ContainerRow} from "../protocol"
import {useDashboard} from "../dashboard"
import type {RowSelectionGesture} from "../composables/useContainerRowGestures"
import {isBlockedRun} from '../blockedRuns'
import {createGridMover, GRID_STOP, handleDashboardKey, openMenu, rootHotkey} from '../dashboardKeyboard'
import {useOrderHold} from '../composables/useOrderHold'
import {containerActions, presentContextActions} from '../composables/contextActions'
import {actionMenuEntries, flatMenuItems} from './ui/menuTree'
const dashboard = useDashboard()
const emit = defineEmits<{cursor: [name: string]; open: [name: string]; showDetails: [name: string, section?: string]; selectionHeight: [height: number]}>()

const props = withDefaults(defineProps<{
    view: FrontPageView
    layout?: ContainerLayout
    cursor?: string | null
    docked?: boolean
    showHeadings?: boolean
    showFilterNotice?: boolean
    /** Keep a repository with no matching container (its heading carries the actions menu). */
    keepEmpty?: boolean
    listedContainers?: string[]
}>(), {showHeadings: true, showFilterNotice: true})
const listed = computed(() => new Set(props.listedContainers ?? props.view.repos.flatMap(
    repo => repo.containers.map(row => row.name),
)))

const selection = computed(() => settings.containerFilter === "all" ? null
    : props.view.filters?.[settings.containerFilter] ?? {visible: [], context: []})
const context = computed(() => new Set(selection.value?.context ?? []))
const expanded = ref<Record<string, boolean>>({})
const folded = ref(new Set<string>())
function toggleFold(prefix: string) {
    if (!folded.value.delete(prefix)) folded.value.add(prefix)
}
const quiet = computed(() => {
    const visible = new Set(selection.value?.visible ?? [])
    return Object.fromEntries(ordered.value.map(repo => {
        const hidden = selection.value ? repo.containers.filter(row => !visible.has(row.name)) : []
        return [repo.prefix, {count: hidden.length, stopped: hidden.filter(row => row.state.toLowerCase() === 'stopped').length}]
    }))
})
const sortSettings = computed(() => dashboard?.state.viewSettings)
const sortable = computed(() => new Set(sortSettings.value?.fields.filter(field => field.sortable).map(field => field.name) ?? []))
function sortBy(name: string) {
    dashboard?.sortViewBy(name)
}
const grid = ref<HTMLElement>()
/** While the user is on a card, surviving cards keep their places; the end of the hold applies the latest order. */
const held = useOrderHold(grid)
const order = ref<Record<string, string[]>>({})
const repoOrder = ref<string[]>([])
let appliedSort: string | null | undefined
watch([() => props.view.repos, () => sortSettings.value?.sort_field ?? null, held], ([repos, sortField, held]) => {
    const reset = !held && (!!sortField || appliedSort !== sortField)
    if (!held) appliedSort = sortField
    const prefixes = repos.map(repo => repo.prefix)
    const keptRepos = held ? repoOrder.value.filter(prefix => prefixes.includes(prefix)) : []
    repoOrder.value = [...keptRepos, ...prefixes.filter(prefix => !keptRepos.includes(prefix))]
    const next: Record<string, string[]> = {}
    for (const repo of repos) {
        // Stabilize roots and siblings, not the flattened tree: a new descendant
        // must stay inside its parent's subtree rather than follow unrelated roots.
        const parents = new Map<string, string | undefined>()
        const ancestors: ContainerRow[] = []
        for (const row of repo.containers) {
            while (ancestors.length && ancestors[ancestors.length - 1].depth >= row.depth) ancestors.pop()
            parents.set(row.name, ancestors.at(-1)?.name)
            ancestors.push(row)
        }
        const names = repo.containers.map(row => row.name)
        // A chosen sort is the whole order; the running-first partition is only the default's.
        if (sortField && !held) { next[repo.prefix] = names; continue }
        const present = new Set(names)
        const kept = reset ? [] : (order.value[repo.prefix] ?? []).filter(name => present.has(name))
        const known = new Set(kept)
        const siblings = new Map<string | undefined, string[]>()
        for (const name of [...kept, ...names.filter(name => !known.has(name))]) {
            const parent = parents.get(name)
            const group = siblings.get(parent) ?? []
            group.push(name)
            siblings.set(parent, group)
        }
        // Preserve reading order within each state, but accept the server's
        // running-first partition when a root or sibling changes state.
        const ranks = new Map(repo.containers.map(row => [row.name, row.create_phase ? 0 : row.state === 'Running' ? 1 : 2]))
        if (!held) for (const group of siblings.values()) {
            group.sort((a, b) => ranks.get(a)! - ranks.get(b)!)
        }
        const flattened: string[] = []
        const pending = [...(siblings.get(undefined) ?? [])].reverse()
        while (pending.length) {
            const name = pending.pop()!
            flattened.push(name)
            pending.push(...[...(siblings.get(name) ?? [])].reverse())
        }
        next[repo.prefix] = flattened
    }
    order.value = next
}, {immediate: true, flush: "sync"})
const ordered = computed(() => repoOrder.value.flatMap(prefix => props.view.repos.find(repo => repo.prefix === prefix) ?? []).map(repo => {
    const rows = new Map(repo.containers.map(row => [row.name, row]))
    return {...repo, containers: (order.value[repo.prefix] ?? []).flatMap(name => {
        const row = rows.get(name)
        return row ? [row] : []
    })}
}))
const repos = computed(() => {
    // The table follows the snapshot order; cards keep their stable reading order.
    const source = props.layout === "list" ? props.view.repos : ordered.value
    if (!selection.value) return source
    const visible = new Set(selection.value.visible)
    return source.map(repo => ({...repo,
        containers: repo.containers.filter(row => (!props.showHeadings && expanded.value[repo.prefix]) || visible.has(row.name)),
    })).filter(repo => props.keepEmpty || repo.containers.length > 0 || (!props.showHeadings && quiet.value[repo.prefix].count > 0))
})
function families(rows: ContainerRow[]) {
    const names = new Set(rows.map(row => row.name))
    const children = new Map<string, ContainerRow[]>()
    for (const row of rows) {
        const parent = row.child?.orchestrator
        if (parent && names.has(parent)) children.set(parent, [...(children.get(parent) ?? []), row])
    }
    const assigned = new Set<string>()
    const result: {row: ContainerRow; children: ContainerRow[]}[] = []
    function append(row: ContainerRow) {
        if (assigned.has(row.name)) return
        assigned.add(row.name)
        const descendants: ContainerRow[] = []
        const pending = [...(children.get(row.name) ?? [])].reverse()
        while (pending.length) {
            const child = pending.pop()!
            if (assigned.has(child.name)) continue
            assigned.add(child.name)
            descendants.push(child)
            pending.push(...[...(children.get(child.name) ?? [])].reverse())
        }
        result.push({row, children: descendants})
    }
    for (const row of rows) if (!row.child?.orchestrator || !names.has(row.child.orchestrator)) append(row)
    for (const row of rows) append(row)
    return result
}
const table = ref<InstanceType<typeof ContainerList>>()
defineExpose({tableViewport: computed(() => table.value?.viewport ?? null)})
const selectionBar = ref<HTMLElement>()
watch(selectionBar, (bar, _old, onCleanup) => {
    const measure = () => emit('selectionHeight', bar?.offsetHeight ?? 0)
    measure()
    if (!bar || typeof ResizeObserver === 'undefined') return
    const observer = new ResizeObserver(measure)
    observer.observe(bar)
    onCleanup(() => observer.disconnect())
}, {flush: 'post'})
const selecting = ref(false)
const selected = ref<string[]>([])
let anchor: string | null = null
const filteredNames = computed(() => repos.value.flatMap(repo => repo.containers.map(row => row.name)))
const visibleNames = computed(() => repos.value.flatMap(repo => folded.value.has(repo.prefix) ? [] : repo.containers.map(row => row.name)))
function closeSelection() { mergePicks.value = null; selecting.value = false; if (selected.value.length) selected.value = []; anchor = null }
// Merge-target mode, as the terminal dashboard's: the marked containers are the
// sources and stay parked while clicks and Space pick targets among the rows the
// server's merge entry offers. Browser-local presentation state only.
const mergePicks = ref<string[] | null>(null)
/** The server's bulk merge entry for the marks, with the rows it may merge into. */
const mergeAction = computed(() => dashboard?.bulkAction('merge'))
const mergeEligible = computed(() => new Set(mergePicks.value === null ? [] : mergeAction.value?.targets ?? []))
/** The picks still eligible, in listing order (a refresh drops the others). */
const mergeTargets = computed(() => visibleNames.value.filter(name => mergePicks.value?.includes(name) && mergeEligible.value.has(name)))
const ineligible = computed(() => new Set(mergePicks.value === null ? []
    : props.view.repos.flatMap(repo => repo.containers.map(row => row.name)).filter(name => !mergeEligible.value.has(name))))
/** The rows drawn as picked: the merge targets in the mode, else the marks. */
const shownSelected = computed(() => mergePicks.value === null ? selected.value : mergeTargets.value)
function beginMerge() {
    bulkMenuOpen.value = false
    if (!mergeAction.value?.targets?.length) {
        dashboard?.reportActionNotice('No running clone-mode container to merge into')
        return
    }
    mergePicks.value = []
}
function submitMerge() {
    const cursor = currentCursor()
    const targets = mergeTargets.value.length ? mergeTargets.value
        : cursor?.kind === 'container' && mergeEligible.value.has(cursor.id) ? [cursor.id] : []
    // Refused with the marks and picks kept, for when the state is current again.
    if (!targets.length || !dashboard || dashboard.refuseRun()) return
    dashboard.runMerge([...selected.value], targets)
    closeSelection()
}
watch(selected, names => { if (!names.length) mergePicks.value = null })
function selectRow(name: string, gesture: RowSelectionGesture) {
    if (mergePicks.value !== null) {
        if (!mergeEligible.value.has(name)) return
        mergePicks.value = mergePicks.value.includes(name) ? mergePicks.value.filter(value => value !== name) : [...mergePicks.value, name]
        return
    }
    selecting.value = true
    const names = visibleNames.value
    if (gesture.shiftKey && anchor && names.includes(anchor)) {
        const first = names.indexOf(anchor), last = names.indexOf(name)
        selected.value = names.filter(candidate => selected.value.includes(candidate) || names.slice(Math.min(first, last), Math.max(first, last) + 1).includes(candidate))
    } else {
        selected.value = selected.value.includes(name) ? selected.value.filter(value => value !== name) : [...selected.value, name]
        anchor = name
    }
}
const selectedStates = new Map<string, string>()
const missingSelected = new Map<string, ReturnType<typeof setTimeout>>()
function clearMissing(name: string) {
    const timer = missingSelected.get(name)
    if (timer !== undefined) clearTimeout(timer)
    return missingSelected.delete(name)
}
let lastRequest = ''
watch([selected, filteredNames, () => props.view.repos, () => dashboard?.state.actionsDisabled], () => {
    if (dashboard?.state.actionsDisabled) { closeSelection(); return }
    const rows = new Map(props.view.repos.flatMap(repo => repo.containers.map(row => [row.name, row] as const)))
    const retained = selected.value.filter(name => !rows.has(name) || filteredNames.value.includes(name))
    if (retained.length !== selected.value.length) { selected.value = retained; return }
    for (const name of selectedStates.keys()) if (!selected.value.includes(name)) selectedStates.delete(name)
    for (const name of missingSelected.keys()) if (!selected.value.includes(name)) clearMissing(name)
    let returned = false
    for (const name of selected.value) {
        const row = rows.get(name)
        if (row) {
            returned = clearMissing(name) || returned
            selectedStates.set(name, JSON.stringify([row.actions_key, row.state, row.phase, row.job ?? null]))
        } else if (!missingSelected.has(name)) {
            missingSelected.set(name, setTimeout(() => {
                missingSelected.delete(name)
                selected.value = selected.value.filter(candidate => candidate !== name)
            }, 10_000))
        }
    }
    const signature = JSON.stringify([...selected.value].sort().map(name => [name, selectedStates.get(name) ?? null]))
    if (signature !== lastRequest || returned) {
        lastRequest = signature
        dashboard?.getBulkActions(selected.value)
    }
})
/** Esc leaves the merge-target mode first, back to the parked marks. */
function leaveSelection() {
    if (mergePicks.value !== null) mergePicks.value = null
    else closeSelection()
}
/** The table's Escape; the cards' belongs to `cardKey`. */
function escapeSelection(event: KeyboardEvent) {
    if (props.layout !== 'list') return
    if (event.defaultPrevented || (event.target instanceof Element && event.target.closest('[role="menu"], [role="dialog"]'))) return
    if (event.key !== 'Escape' || !selecting.value) return
    event.preventDefault()
    leaveSelection()
}
// The cursor row has a kind, as in the terminal dashboard: a repository heading
// row or a container row. The page owns the container cursor (its details pane
// follows it); a heading cursor is the list's own and leaves the pane as it was.
type CursorRow = {kind: 'repository' | 'container'; id: string}
const repoCursor = ref<string | null>(null)
watch(() => props.cursor, () => { repoCursor.value = null })
function setCursor(row: CursorRow) {
    repoCursor.value = row.kind === 'repository' ? row.id : null
    if (row.kind === 'container') emit('cursor', row.id)
}
const cursorRows = computed<CursorRow[]>(() => repos.value.flatMap(repo => [{kind: 'repository' as const, id: repo.prefix},
    ...(folded.value.has(repo.prefix) ? [] : repo.containers.map(row => ({kind: 'container' as const, id: row.name})))]))
function cursorElement(row: CursorRow) {
    return Array.from(document.querySelectorAll<HTMLElement>(row.kind === 'repository' ? '[data-repo-heading]' : '[data-container]'))
        .find(element => (row.kind === 'repository' ? element.dataset.repoHeading : element.dataset.container) === row.id)
}
/** The table's cursor row, or in the cards layout the focused card or heading. */
function currentCursor(): CursorRow | null {
    if (props.layout === 'list') return repoCursor.value !== null ? {kind: 'repository', id: repoCursor.value}
        : props.cursor ? {kind: 'container', id: props.cursor} : null
    return rowOf(document.activeElement?.closest<HTMLElement>('[data-container], [data-repo-heading]'))
}
/** The row a list key acts on: in the table, the row holding a focused inner link or
 *  button (tabbing to or clicking one does not move the cursor), else the cursor row. */
function focusedRow(): CursorRow | null {
    const active = document.activeElement
    const row = props.layout === 'list' ? active?.closest<HTMLElement>('tr[data-container], tr[data-repo-heading]') : null
    return row && row !== active ? rowOf(row) : currentCursor()
}
function rowOf(focused: HTMLElement | null | undefined): CursorRow | null {
    if (focused?.dataset.repoHeading !== undefined) return {kind: 'repository', id: focused.dataset.repoHeading}
    return focused?.dataset.container ? {kind: 'container', id: focused.dataset.container} : null
}
const marked = computed(() => selecting.value && selected.value.length > 0)
const bulkMenuOpen = ref(false)
function runBulk(verb: string) {
    // The marks' actions (and their verbs) belong to the previous marks until the reply arrives.
    if (dashboard?.state.bulkActionsPending || dashboard?.refuseRun()) return
    if (verb === 'merge') beginMerge()
    else dashboard?.runBulkAction(verb, selected.value)
}
/** The cursor row's menu, from the shared menu contract (what its menu button opens). */
function rowMenu(row: CursorRow) {
    const sections = dashboard?.state.menuSections
    return row.kind === 'repository'
        ? actionMenuEntries(presentContextActions(dashboard?.state.repositoryMenus[row.id] ?? []), sections)
        : actionMenuEntries(presentContextActions(containerActions(dashboard?.state.actionMenus[row.id] ?? [])), sections)
}
/** The cursor row's own menu button (a row holds one; the data attribute marks it). */
function rowMenuTrigger(row: CursorRow) {
    return cursorElement(row)?.querySelector<HTMLElement>('[data-row-menu]')
}
/** Enter opens the cursor row's menu, or the bulk menu with marks; a letter is Enter plus that letter. */
function menuKey(key: string): boolean {
    if (mergePicks.value !== null) {
        if (key === 'Enter') submitMerge()
        return key === 'Enter'
    }
    if (marked.value) {
        if (key === 'Enter') { bulkMenuOpen.value = true; return true }
        // With marks only bulk letters count (runBulk waits for the current marks' actions).
        const action = dashboard?.state.bulkActions.find(candidate => candidate.hotkey === key)
        if (action) runBulk(action.verb)
        return !!action
    }
    const row = focusedRow()
    if (!row || !dashboard) return false
    if (key !== 'Enter' && !rootHotkey(rowMenu(row), key)) {
        // A letter whose run is closed only for now says so instead of doing nothing.
        const items = row.kind === 'repository' ? dashboard.state.repositoryMenus[row.id] : dashboard.state.actionMenus[row.id]
        const closed = flatMenuItems(items ?? []).some(item => item.hotkey === key && isBlockedRun(item))
        return closed && dashboard.refuseRun()
    }
    const trigger = rowMenuTrigger(row)
    if (!trigger) return false
    openMenu(trigger, key === 'Enter' ? undefined : key)
    return true
}
// The card grid is one tab stop: the card or heading last focused, else the first card.
// Its controls are Tab stops only while focus is on it or inside it.
const gridStop = ref<CursorRow | null>(null)
const gridActive = ref(false)
const sameRow = (a: CursorRow | null | undefined, b: CursorRow | null | undefined) => !!a && !!b && a.kind === b.kind && a.id === b.id
const tabStop = computed(() => cursorRows.value.find(row => sameRow(row, gridStop.value))
    ?? cursorRows.value.find(row => row.kind === 'container') ?? cursorRows.value[0])
function gridFocus(kind: CursorRow['kind'], id: string): 'none' | 'card' | 'controls' {
    return !sameRow(tabStop.value, {kind, id}) ? 'none' : gridActive.value ? 'controls' : 'card'
}
const stopAt = (target: EventTarget | null) => target instanceof Element && grid.value?.contains(target) ? target.closest<HTMLElement>(GRID_STOP) : null
/** The element that holds focus in the grid, or gave it to the menu it still has open. */
let focusAt: {element: HTMLElement; row: CursorRow; away: boolean} | undefined
function gridFocusIn(event: FocusEvent) {
    const row = rowOf(stopAt(event.target))
    gridActive.value = !!row
    if (row) gridStop.value = row
    focusAt = row ? {element: event.target as HTMLElement, row, away: false} : undefined
}
function gridFocusOut(event: FocusEvent) {
    if (!stopAt(event.relatedTarget)) gridActive.value = false
    if (focusAt) focusAt.away = true
}
function focusStop(stop: HTMLElement) {
    stop.focus({preventScroll: true})
    stop.scrollIntoView?.({block: 'nearest'})
}
// A control can make way for another, as the phase does for work in progress, and a card
// can be drawn anew, as when it joins its orchestrator's family. Focus then falls to the
// page without an event and goes to the same container's card; that of a removed one goes
// nowhere, and focus that had moved on before stays where it is.
function refocus() {
    if (!focusAt || document.activeElement !== document.body) return
    const {element, row, away} = focusAt
    // A control may leave in the very step that closes its menu, which then has nothing to return to.
    if (away && (element.isConnected || element.getAttribute('aria-expanded') !== 'true')) return
    focusAt = undefined
    const next = element.isConnected ? element : cursorElement(row)
    if (next) next.focus({preventScroll: true})
    else gridActive.value = false
}
watch(grid, (element, _previous, onCleanup) => {
    if (!element) return
    const observer = new MutationObserver(refocus)
    observer.observe(element, {subtree: true, childList: true})
    onCleanup(() => observer.disconnect())
}, {flush: 'post', immediate: true})

const nextStop = createGridMover()
/** Every key of the card grid; Tab is the browser's, over the stops above. */
function cardKey(key: string, event: KeyboardEvent): boolean {
    const active = document.activeElement
    const stop = stopAt(active)
    const inside = !!stop && stop !== active
    if (key === 'Escape') {
        const used = inside || selecting.value || !!stop
        if (inside) focusStop(stop)
        else if (selecting.value) leaveSelection()
        else stop?.blur()
        return used
    }
    // A control keeps the horizontal arrows, and one with a menu all four.
    const arrow = key.startsWith('Arrow')
    if (inside && arrow && (key === 'ArrowLeft' || key === 'ArrowRight' || active!.closest('[aria-haspopup]'))) return false
    const next = nextStop(Array.from(grid.value?.querySelectorAll<HTMLElement>(GRID_STOP) ?? []), stop, key)
    if (next) { focusStop(next); return true }
    if (key === 'Enter' && event.shiftKey && stop?.dataset.container && !inside && !selecting.value) {
        // What a click on the card's body does: its session, the chooser, or the container.
        stop.querySelector<HTMLElement>('[data-card-surface]')?.click()
        return true
    }
    return false
}
function moveKey(key: string): boolean {
    if (key === '/') {
        document.querySelector<HTMLElement>('[aria-label^="Container filter:"]')?.focus()
        return true
    }
    const rows = cursorRows.value
    const current = focusedRow()
    const index = current ? rows.findIndex(row => row.kind === current.kind && row.id === current.id) : -1
    const direction = key === 'j' || key === 'ArrowDown' ? 1 : key === 'k' || key === 'ArrowUp' ? -1 : 0
    if (direction && rows.length) {
        const next = rows[index < 0 ? (direction > 0 ? 0 : rows.length - 1) : Math.max(0, Math.min(rows.length - 1, index + direction))]
        setCursor(next)
        const element = cursorElement(next)
        element?.focus({preventScroll: true})
        element?.scrollIntoView?.({block: 'nearest'})
        return true
    }
    return false
}
/** Space toggles the cursor container's mark, or its target pick in merge-target mode, in both layouts. */
function spaceKey(key: string): boolean {
    const current = currentCursor()
    if (key !== ' ' || current?.kind !== 'container' || dashboard?.state.actionsDisabled !== false) return false
    selectRow(current.id, {shiftKey: false, ctrlKey: false})
    return true
}
const LIST_KEYS = ['j', 'k', 'ArrowDown', 'ArrowUp', '/']
/** The list's own areas (the table, the cards' repository sections, the selection bar) carry data-list-keys. */
const LIST_AREAS = '[data-list-keys]'
function listKey(event: KeyboardEvent) {
    // List keys reach the list from anywhere in it, inner links and buttons included;
    // those keep Enter and Space for their own activation. The shared guard yields to
    // an open menu or dialog and to text entry; a closed column menu keeps its keys.
    const target = event.target instanceof Element ? event.target : null
    if (props.layout !== 'list') {
        // Movement and Escape work from anywhere on the page, as they do in the table once its cursor is set.
        handleDashboardKey(event, {menu: () => {}, help: () => {}, move: cardKey})
        if (event.defaultPrevented) return
    }
    // A focused control elsewhere on the page (title bar, details pane) keeps its keys.
    if (target && target !== document.body && target !== document.documentElement && !target.closest(LIST_AREAS)) return
    if (target?.closest('thead [aria-haspopup="menu"]')) return
    const table = props.layout === 'list'
    const letter = event.key.length === 1 && !LIST_KEYS.includes(event.key) && event.key !== ' '
    const inner = table ? target?.closest('tbody a[href], tbody button, tbody [tabindex]:not(tr)')
        : target?.closest(':is([data-container], [data-repo-heading]) :is(a[href], button, [tabindex])')
    // The selection bar's own controls keep Enter and Space in both layouts.
    const bar = target?.closest('.floating-selection :is(a[href], button, [tabindex])')
    if ((inner || bar) && !LIST_KEYS.includes(event.key) && !letter) return
    handleDashboardKey(event, {menu: () => {}, help: () => {}, move: key =>
        (table && moveKey(key)) || spaceKey(key) || ((key === 'Enter' || letter) && menuKey(key))})
}
onMounted(() => { window.addEventListener('keydown', escapeSelection); window.addEventListener('keydown', listKey) })
onBeforeUnmount(() => {
    if (selected.value.length) dashboard?.getBulkActions([])
    window.removeEventListener('keydown', escapeSelection)
    window.removeEventListener('keydown', listKey)
    for (const name of missingSelected.keys()) clearMissing(name)
})
</script>

<template>
    <p v-if="showFilterNotice && settings.containerFilter !== 'all'" class="filter-notice muted" role="status">Showing: {{ settings.containerFilter === 'active' ? 'Active' : 'Running' }} · <Button variant="text" @click="updateSettings({containerFilter: 'all'})">show all</Button></p>
    <p v-if="repos.length === 0" class="muted">{{ settings.containerFilter === 'all' ? 'No repositories.' : 'No matching containers.' }}</p>
    <ContainerList ref="table" v-if="layout === 'list' && repos.length" :sort-field="sortSettings?.sort_field ?? null" :sort-desc="sortSettings?.sort_desc ?? false" :sortable="sortable" @sort="sortBy" :columns="view.columns" :repos="repos" :folded="folded"
        :context="context" :selection-enabled="dashboard?.state.actionsDisabled === false"
        :selecting="selecting" :selected="shownSelected" :ineligible="ineligible" :cursor="repoCursor === null ? cursor : null" :repo-cursor="repoCursor" :docked="docked" @show-details="(name, section) => { repoCursor = null; emit('showDetails', name, section) }" @select="selectRow" @cursor="setCursor({kind: 'container', id: $event})" @repo-cursor="setCursor({kind: 'repository', id: $event})" @open="emit('open', $event)">
        <template #heading="{repo}"><RepoHeading class="repo-heading table-heading" :repo="repo" :folded="folded.has(repo.prefix)" @fold="toggleFold(repo.prefix)" /></template>
    </ContainerList>
    <template v-else>
        <div ref="grid" class="grid" @focusin="gridFocusIn" @focusout="gridFocusOut">
        <section v-for="repo in repos" :key="repo.prefix" class="repo" :data-repo="repo.prefix" data-list-keys>
            <h2 v-if="showHeadings" class="repo-heading" :class="{live: !!dashboard}" :data-repo-heading="repo.prefix" :tabindex="gridFocus('repository', repo.prefix) === 'none' ? -1 : 0">
                <RepoHeading :repo="repo" :tabbable="gridFocus('repository', repo.prefix) === 'controls'" :folded="layout === undefined ? undefined : folded.has(repo.prefix)" @fold="toggleFold(repo.prefix)" />
            </h2>
            <template v-if="!folded.has(repo.prefix)">
                <p v-if="repo.containers.length === 0 && (showHeadings || !quiet[repo.prefix]?.count)" class="muted empty">{{ settings.containerFilter === 'all' ? 'No containers.' : 'No matching containers.' }}</p>
                <ul v-else class="rows">
                    <template v-for="group in families(repo.containers)" :key="group.row.name">
                        <li v-if="group.children.length" class="family" :data-family="group.row.name">
                            <div class="family-heading"><span class="family-badge">orchestrator</span><strong :title="group.row.short_name">{{ group.row.short_name }}</strong><span>· {{ group.row.child_count }} {{ group.row.child_count === 1 ? 'child' : 'children' }}</span></div>
                            <ul class="family-rows">
                                <ContainerCard v-for="c in [group.row, ...group.children]" :key="c.name" :row="c" :grid-focus="gridFocus('container', c.name)" :prefix="repo.prefix" :context="context.has(c.name)" :selection-enabled="dashboard?.state.actionsDisabled === false" :selecting="selecting" :selected="shownSelected.includes(c.name)" :ineligible="ineligible.has(c.name)" @select="selectRow(c.name, $event)" />
                            </ul>
                        </li>
                        <ContainerCard v-else :row="group.row" :grid-focus="gridFocus('container', group.row.name)" :prefix="repo.prefix" :context="context.has(group.row.name)" :child-marker="!!group.row.child && !listed.has(group.row.child.orchestrator ?? '')" :selection-enabled="dashboard?.state.actionsDisabled === false" :selecting="selecting" :selected="shownSelected.includes(group.row.name)" :ineligible="ineligible.has(group.row.name)" @select="selectRow(group.row.name, $event)" />
                    </template>
                </ul>
                <Button v-if="!showHeadings && selection && quiet[repo.prefix]?.count" variant="text" :aria-expanded="!!expanded[repo.prefix]" @click="expanded[repo.prefix] = !expanded[repo.prefix]">
                    {{ quiet[repo.prefix].count }} quiet {{ quiet[repo.prefix].count === 1 ? 'container' : 'containers' }}<template v-if="quiet[repo.prefix].stopped"> · {{ quiet[repo.prefix].stopped }} stopped</template>
                </Button>
            </template>
        </section>
        </div>
    </template>
    <footer v-if="showHeadings && selection?.aggregate && (selection.aggregate.hidden_repositories || selection.aggregate.quiet_containers)" class="muted">
        <template v-if="selection.aggregate.hidden_repositories">{{ selection.aggregate.hidden_repositories }} {{ selection.aggregate.hidden_repositories === 1 ? 'repository' : 'repositories' }} hidden</template><template v-if="selection.aggregate.quiet_containers"><template v-if="selection.aggregate.hidden_repositories"> · </template>{{ selection.aggregate.quiet_containers }} quiet {{ selection.aggregate.quiet_containers === 1 ? 'container' : 'containers' }}</template><template v-if="selection.aggregate.stopped"> · {{ selection.aggregate.stopped }} stopped</template> · <Button variant="text" @click="updateSettings({containerFilter: 'all'})">show all</Button>
    </footer>
    <div v-if="selecting && dashboard && !dashboard.state.actionsDisabled" class="selection-space"><div ref="selectionBar" class="floating-selection" data-list-keys :data-bulk-selection="marked || undefined"><SelectionBar v-model:menu-open="bulkMenuOpen" :count="selected.length" :blocked="dashboard.mutationsBlocked" :actions="dashboard.state.bulkActions" :pending="dashboard.state.bulkActionsPending" :merge="mergePicks === null ? undefined : {targets: mergeTargets.length}" @close="mergePicks === null ? closeSelection() : (mergePicks = null)" @select="runBulk" @merge="submitMerge" /></div></div>
</template>

<style scoped>
.selection-space { min-height: calc(var(--md-target-row) * 4); }
.floating-selection { position: fixed; bottom: max(var(--md-space-16), env(safe-area-inset-bottom)); left: var(--md-space-16); right: var(--md-space-16); max-width: var(--md-layout-content-max); margin-inline: auto; z-index: var(--md-layer-sticky); max-height: calc(var(--md-target-row) * 4); overflow-y: auto; }
.filter-notice { margin: var(--md-space-8) 0 0; font-size: var(--md-type-body-medium-size); }
.grid { display: contents; }
.muted { margin-inline: var(--list-gutter, 0); }
.repo { margin: var(--md-space-24) 0; }
.repo-heading {
    font-size: var(--md-type-title-medium-size);
    line-height: var(--md-type-title-medium-line-height);
    font-weight: var(--md-type-title-medium-weight);
    margin: 0 0 var(--md-space-8);
    color: var(--md-on-surface-variant);
}
/* A heading the card mover focuses wears the card focus ring. */
.repo-heading:focus { outline: none; }
.repo-heading:focus-visible { outline: var(--md-focus-ring-width) solid var(--md-primary); outline-offset: var(--md-focus-ring-offset); }
/* Reserve the actions button's height before menus arrive. */
.repo-heading.live { min-height: var(--md-target-min); }
.table-heading { margin: 0; }
.muted { color: var(--md-on-surface-variant); }
/* Fit as many capped columns as possible; a phone gets one. */
.rows { list-style: none; margin: 0; padding: 0; display: grid; grid-template-columns: repeat(auto-fill, minmax(0, min(var(--md-container-card-width), 100%))); gap: var(--md-space-8); }
.family { grid-column: 1 / -1; min-width: 0; list-style: none; padding: var(--md-space-8); margin-inline: calc(var(--md-space-4) - var(--md-space-12)); background: color-mix(in srgb, var(--md-primary-container) 35%, transparent); border-radius: var(--md-shape-medium); }
/* Give the phone family its full overhang even when the cards reach their cap. */
@media (width < 600px) {
    .rows { grid-template-columns: minmax(0, 1fr); }
}
/* Desktop and tablet: the box stays inside the page gutter, so it has no inline
   padding and its cards take the repository grid's own columns (subgrid): family
   cards line up with, and are as wide as, their sibling cards. */
@media (width >= 600px) {
    .family { margin-inline: 0; padding-inline: 0; display: grid; grid-template-columns: subgrid; }
    .family > * { grid-column: 1 / -1; }
    .family-heading { padding-inline: var(--md-space-8); }
    .family-rows.family-rows { grid-template-columns: subgrid; }
}
.family-heading { display: flex; flex-wrap: wrap; align-items: center; gap: var(--md-space-8); margin-bottom: var(--md-space-8); color: var(--md-on-surface-variant); font-size: var(--md-type-label-medium-size); }
.family-heading strong { min-width: 0; overflow: hidden; text-overflow: ellipsis; }
.family-badge { flex: none; padding: 0 var(--md-space-8); border-radius: var(--md-shape-full); background: var(--md-primary); color: var(--md-on-primary); font-weight: var(--md-type-emphasis-weight); }
.family-rows { display: grid; grid-template-columns: repeat(auto-fill, minmax(0, min(var(--md-container-card-width), 100%))); gap: var(--md-space-8); padding: 0; margin: 0; list-style: none; }
.statuses { display: flex; flex-wrap: wrap; gap: var(--md-space-8); }
.name { font-family: var(--md-font-mono); }
.cells { display: flex; flex-wrap: wrap; gap: var(--md-space-4) var(--md-space-16); margin: var(--md-space-8) 0 0; }
.cell { display: flex; gap: var(--md-space-4); max-width: 100%; }
dt { color: var(--md-on-surface-variant); flex-shrink: 0; }
dd { margin: 0; font-family: var(--md-font-mono); overflow-wrap: anywhere; min-width: 0; }
dd pre { margin: 0; font: inherit; white-space: pre; overflow: hidden; text-overflow: ellipsis; }
</style>
