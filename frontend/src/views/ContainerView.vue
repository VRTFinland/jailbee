<script setup lang="ts">
import TitleBar from "../components/TitleBar.vue"
import {computed, nextTick, onBeforeUnmount, ref, watch} from "vue"
import ContainerCard from "../components/ui/ContainerCard.vue"
import ContainerDetails from "../components/ui/ContainerDetails.vue"
import {mergeLiveDetails} from "../components/containerDetailsLive"
import Disclosure from "../components/ui/Disclosure.vue"
import {compactNumber} from "../components/ui/context"
import {isNavigationFailure, NavigationFailureType, useRoute, useRouter} from "vue-router"
import {apiFetch, Unauthorized} from "../api"
import PageNav from "../components/PageNav.vue"
import Button from "../components/ui/Button.vue"
import IconButton from "../components/ui/IconButton.vue"
import Field from "../components/ui/Field.vue"
import ListRow from "../components/ui/ListRow.vue"
import Menu from "../components/ui/Menu.vue"
import StatusChip from "../components/ui/StatusChip.vue"
import Switch from "../components/ui/Switch.vue"
import {useSessionList} from "../composables/useSessionList"
import {useAgentSessionStart} from "../composables/useAgentSessionStart"
import {sessionStatus} from "../components/ui/status"
import {closedFor} from "../blockedRuns"
import {useDashboard} from "../dashboard"
import {usePager} from "../composables/usePager"
import type {ContainerSessionHistory, ContainerSessionList, ContainerSession} from "../protocol"

const readableTop = ref(0)
const pager = usePager(() => readableTop.value)
const route = useRoute()
const router = useRouter()
const {liveOnly} = useSessionList()
const name = computed(() => String(route.params.name))
const dashboard = useDashboard()
const rows = computed(() => dashboard?.state.view?.repos.flatMap(repo => repo.containers) ?? [])
const info = computed(() => rows.value.find(row => row.name === name.value))
const details = ref<import('../protocol').ContainerDetailsView | null>(null)
const detailsError = ref<string | null>(null)
const fields = computed(() => {
    const prefs = dashboard?.state.cardSettings
    return prefs?.popup ?? (prefs?.fields.length ? prefs.fields.filter(field => field.popup_default !== false).map(field => field.name) : null)
})
let cancelDetails: (() => void) | undefined
watch(name, (selected, previous) => {
    cancelDetails?.()
    if (!previous || previous !== selected) details.value = null
    detailsError.value = null
    cancelDetails = dashboard?.containerDetails(selected, (value, message) => {
        details.value = value
        detailsError.value = message ?? null
    })
}, {immediate: true})
onBeforeUnmount(() => cancelDetails?.())
/**
 * The fetched details with the live parts from the front page's row: the card
 * and resource samples change on every gather, and the details are fetched
 * again only when the container's lifecycle changes (`Dashboard.detailsKey`).
 */
const shownDetails = computed(() => mergeLiveDetails(details.value, info.value?.card))
const resourceFields = computed(() => route.query.section === 'activity' && fields.value != null
    ? [...new Set([...fields.value, 'cpu', 'memory'])]
    : fields.value)
const detailsOpen = ref(false)
const childrenOpen = ref(false)
watch(name, () => { detailsOpen.value = false; childrenOpen.value = children.value.length > 0 })
const detailSummary = computed(() => {
    const value = shownDetails.value
    if (!value) return ''
    const seconds = value.uptime_seconds
    const uptime = seconds == null ? 'unknown' : seconds < 60 ? `${Math.floor(seconds)}s` : seconds < 3600 ? `${Math.floor(seconds / 60)}m` : `${Math.floor(seconds / 3600)}h`
    const exceptions = value.card.exceptions
    const count = exceptions ? exceptions.mounts.filter(m => m.attached).length + exceptions.egress.length : 'unknown'
    return `${count} ${count === 1 ? 'exception' : 'exceptions'} · Uptime ${uptime} · Tokens ${value.card.fresh_tokens == null ? 'unknown' : compactNumber(value.card.fresh_tokens)}`
})
const detailsBody = ref<HTMLElement | null>(null)
const childrenSection = ref<HTMLElement | null>(null)
let scrolledSection: string | null = null
async function scrollSection(repeat = false) {
    const section = route.query.section
    const key = details.value && typeof section === 'string' ? `${name.value}/${section}` : null
    if (!key) { scrolledSection = null; return }
    if (!repeat && scrolledSection === key) return
    if (section === 'children') childrenOpen.value = true
    else if (section !== 'attention') detailsOpen.value = true
    await nextTick()
    const target = section === 'children' ? childrenSection.value
        : [...(detailsBody.value?.querySelectorAll<HTMLElement>('[data-section]') ?? [])]
            .find(element => element.dataset.section === section)
    if (target) {
        scrolledSection = key
        target.scrollIntoView({block: 'start'})
    }
}
watch([name, () => route.query.section, details, fields], () => scrollSection(), {flush: 'post', immediate: true})
// Vue Router reports a duplicate navigation when the same section link is
// activated again. Only that explicit activation repeats the jump.
const removeAfterEach = router.afterEach((to, _from, failure) => {
    if (failure && isNavigationFailure(failure, NavigationFailureType.duplicated)
        && to.name === 'container' && to.params.name === name.value) void scrollSection(true)
})
onBeforeUnmount(removeAfterEach)
const fileRoot = computed(() => dashboard?.state.fileRoots?.find(root => root.name === name.value))
function openFiles() {
    if (!fileRoot.value?.path || fileRoot.value.state !== "Running") return
    void router.push({name: "container-files", params: {name: name.value, path: fileRoot.value.path.split("/").filter(Boolean)}})
}
const children = computed(() => rows.value.filter(row => row.child?.orchestrator === name.value))
watch(() => children.value.length, (count, previous) => {
    if (count && !previous) childrenOpen.value = true
}, {immediate: true})
const live = ref<ContainerSessionList | null>(null)
const history = ref<ContainerSessionHistory | null>(null)
const repoPrefix = computed(() => live.value?.repo ?? history.value?.repo ?? dashboard?.state.view?.repos.find(repo => repo.containers.some(row => row.name === name.value))?.prefix)
const crumbs = computed(() => [
    {label: "JailBee", to: {name: "front"}},
    ...(repoPrefix.value ? [{label: repoPrefix.value, to: {name: "repo", params: {prefix: repoPrefix.value}}}] : []),
])
const historyPage = ref(0)
const search = ref("")
const historyQuery = ref("")
const historyTotal = ref(0)
const historyPageSize = 20
const historyPages = computed(() => Math.max(1, Math.ceil(historyTotal.value / historyPageSize)))

watch(search, (value, _previous, onCleanup) => {
    const timer = window.setTimeout(() => {
        historyPage.value = 0
        historyQuery.value = value.trim()
    }, 300)
    onCleanup(() => window.clearTimeout(timer))
})
const historyFailed = ref(false)
const closed = computed(() => closedFor(dashboard?.mutationsBlocked))
const {start: startSession, starting} = useAgentSessionStart(() => name.value)
const newSession = computed(() => live.value?.new_session ?? null)
const newSessionLabel = computed(() => newSession.value?.effective ? `New session (${newSession.value.effective})` : "New session")
const otherAgents = computed(() => (newSession.value?.agents ?? []).map(agent => ({value: agent, label: `New session with ${agent}`})))
function openSession(agent: string | null = null) {
    void startSession({agent})
}
/** Whether Resume reopens `session`: an ended session of an agent the server can resume. */
function canResume(session: ContainerSession): boolean {
    return !session.live && (newSession.value?.resumable ?? []).includes(session.agent)
}
/** Resume an ended session with the container's effective runner, which runs its agent. */
function resumeSession(session: ContainerSession) {
    void startSession({sessionId: session.session_id})
}
const error = ref<string | null>(null)
/** Live sessions first: they come from the snapshot and render at once. The
 * history is a request of its own and joins the list when it arrives. */
const sessions = computed(() => {
    if (liveOnly.value) return live.value?.sessions ?? []
    // The two answers come from different snapshots: a session that went live
    // in between is in both, and is shown once, as live.
    const shown = new Set((live.value?.sessions ?? []).map(s => `${s.agent}/${s.session_id}`))
    const earlier = (history.value?.sessions ?? []).filter(s => !shown.has(`${s.agent}/${s.session_id}`))
    return [...(live.value?.sessions ?? []), ...earlier]
})
const historyPending = computed(() => history.value === null && !historyFailed.value)

const dateFormat = new Intl.DateTimeFormat(undefined, {dateStyle: "medium", timeStyle: "short"})

function when(iso: string): string {
    return dateFormat.format(new Date(iso))
}

function sessionLinkLabel(session: ContainerSession): string {
    return [session.title, sessionStatus(session)?.label, session.agent,
        session.last_activity ? when(session.last_activity) : null, session.models.join(", ")]
        .filter(Boolean).join(" ")
}

watch(name, async (selected, _previous, onCleanup) => {
    let current = true
    onCleanup(() => { current = false })
    live.value = null
    historyPage.value = 0
    search.value = ""
    historyQuery.value = ""
    historyTotal.value = 0
    error.value = null
    pager.page.value = 0
    window.scrollTo(0, 0)
    pager.measure()
    const base = `/api/containers/${encodeURIComponent(selected)}/sessions`
    const liveRequest = apiFetch<ContainerSessionList>(base)
    try {
        const result = await liveRequest
        if (!current) return
        live.value = result
        await nextTick()
        pager.measure()
    } catch (e) {
        if (!current) return
        if (e instanceof Unauthorized) {
            await router.push({name: "login"})
        } else if (e instanceof Error && e.message.startsWith("API error 404")) {
            error.value = "Container not found."
        } else {
            error.value = "The sessions could not be loaded."
        }
        return
    }
}, {immediate: true})

watch([name, historyPage, historyQuery, liveOnly], async ([selected, page, query, onlyLive], previous, onCleanup) => {
    const resetPosition = previous?.[0] === selected
    let current = true
    onCleanup(() => { current = false })
    history.value = null
    historyFailed.value = false
    if (onlyLive) return
    try {
        const params = new URLSearchParams({limit: String(historyPageSize), offset: String(page * historyPageSize)})
        if (query) params.set("q", query)
        const result = await apiFetch<ContainerSessionHistory>(
            `/api/containers/${encodeURIComponent(selected)}/sessions/history?${params}`,
        )
        if (!current) return
        historyTotal.value = result.total
        const lastPage = historyPages.value - 1
        if (page > lastPage) {
            // History can shrink between requests; fetch the last valid page.
            historyPage.value = lastPage
            return
        }
        history.value = result
        await nextTick()
        if (resetPosition) {
            pager.page.value = 0
            window.scrollTo(0, 0)
        }
        pager.measure()
    } catch (e) {
        if (!current) return
        if (e instanceof Unauthorized) await router.push({name: "login"})
        else historyFailed.value = true
    }
}, {immediate: true})
</script>

<template>
    <div>
        <TitleBar @readable-top="readableTop = $event" :title="info?.short_name ?? name" :crumbs="crumbs" context="container" :container="name" />
        <div class="page">
            <ul v-if="info" class="container-card"><ContainerCard :row="info" :prefix="repoPrefix" include-ancestors /></ul>
            <div v-if="shownDetails" ref="detailsBody">
                <ContainerDetails :details="shownDetails" part="attention" />
                <Disclosure v-model:open="detailsOpen" label="Details" :detail="detailSummary" />
                <ContainerDetails v-if="detailsOpen" :details="shownDetails" :fields="resourceFields" part="details" />
            </div>
            <p v-else-if="dashboard" role="status">{{ detailsError ?? 'Loading details…' }}</p>
            <p v-if="info?.child" class="parent">
                Child of <router-link v-if="info.child.orchestrator" :to="{name: 'container', params: {name: info.child.orchestrator}}">{{ info.child.orchestrator_short_name }}</router-link><span v-else>{{ info.child.orchestrator_short_name }}</span>
                · {{ info.child.state }}<template v-if="info.child.runner"> · {{ info.child.runner }}</template>
                <template v-if="!rows.some(row => row.name === info?.child?.orchestrator)"> · orchestrator not listed</template>
            </p>
            <section v-if="info?.orchestrator || children.length" ref="childrenSection" class="children" aria-label="Children">
                <Disclosure v-model:open="childrenOpen" :label="`Children (${children.length})`" />
                <p v-if="childrenOpen && !children.length" class="muted">No children.</p>
                <ul v-else-if="childrenOpen">
                    <li v-for="child in children" :key="child.name" class="child"><ul class="child-card"><ContainerCard :row="child" :prefix="dashboard?.state.view?.repos.find(repo => repo.containers.some(row => row.name === child.name))?.prefix" include-ancestors /></ul>
                        <p v-if="child.child" class="child-facts">State: {{ child.child.state }}<template v-if="child.child.runner"> · Runner: {{ child.child.runner }}</template></p>
                    </li>
                </ul>
            </section>
            <h2>Sessions</h2>
            <div v-if="newSession || fileRoot" class="new-session">
                <Button v-if="newSession" variant="tonal" icon="add" :aria-label="newSessionLabel" :disabled="starting" v-bind="closed" @click="openSession()">New session</Button>
                <Menu v-if="otherAgents.length" label="New session with another agent" :items="otherAgents" @select="openSession($event)">
                    <template #trigger><IconButton icon="expand" label="New session with another agent" :disabled="starting" v-bind="closed" /></template>
                </Menu>
                <IconButton v-if="fileRoot" icon="folder" :disabled="fileRoot.state !== 'Running' || !fileRoot.path" :label="fileRoot.state !== 'Running' ? 'Browse files (container stopped)' : !fileRoot.path ? 'Browse files (repository directory unavailable)' : 'Browse files'" @click="openFiles" />
                <span v-if="starting" class="muted" role="status">Starting the agent…</span>
            </div>
            <label class="session-filter">
                <Switch v-model="liveOnly" label="Live only" />
                <span>Live only</span>
            </label>
            <p v-if="error" class="notice ui-notice">{{ error }}</p>
            <p v-else-if="live === null" class="muted">Loading…</p>
            <div v-else-if="liveOnly && sessions.length === 0">
                <p class="muted">{{ info?.card?.sessions_known === false ? 'Live sessions unknown: the agents could not be read.' : 'No live sessions.' }}</p>
                <Button variant="tonal" @click="liveOnly = false">Show all sessions</Button>
            </div>
            <p v-else-if="sessions.length === 0 && !historyPending && !historyFailed && !historyQuery" class="muted">No sessions.</p>
            <Field v-if="live !== null && !liveOnly" v-model="search" class="history-search"
                label="Search earlier sessions" type="search" placeholder="Title or session ID" />
            <p v-if="live !== null && !liveOnly && history?.total === 0 && historyQuery" class="muted" role="status">No matches.</p>
            <ul v-if="live !== null && sessions.length" class="sessions">
                <ListRow v-for="s in sessions" :key="`${s.agent}/${s.session_id}`"
                    class="session" :data-live="s.live" :link-label="sessionLinkLabel(s)" one-line
                    :to="{name: 'session', params: {prefix: live.repo, agent: s.agent, sessionId: s.session_id}}">
                    <template #title><span class="title" :class="{fallback: s.title_is_fallback}" :title="s.title">{{ s.title }}</span></template>
                    <template #trailing v-if="sessionStatus(s) || canResume(s)">
                        <StatusChip v-if="sessionStatus(s)" v-bind="sessionStatus(s)!" />
                        <IconButton v-if="canResume(s)" icon="history" :label="`Resume ${s.title}`" :disabled="starting" v-bind="closed" @click="resumeSession(s)" />
                    </template>
                    <template #secondary>
                        <span class="meta">
                            <span class="agent">{{ s.agent }}</span>
                            <time v-if="s.last_activity" :datetime="s.last_activity">{{ when(s.last_activity) }}</time>
                            <span v-if="s.models.length" class="models">{{ s.models.join(", ") }}</span>
                        </span>
                    </template>
                </ListRow>
            </ul>
            <p v-if="live !== null && !liveOnly && historyPending" class="muted">Loading earlier sessions…</p>
            <p v-else-if="live !== null && !liveOnly && historyFailed" class="muted">Earlier sessions could not be loaded.</p>
            <nav v-if="live !== null && !liveOnly" class="history-nav" aria-label="Earlier sessions">
                <IconButton variant="tonal" icon="back" label="Previous earlier sessions" :disabled="historyPending || historyPage === 0" @click="historyPage--" />
                <span aria-live="polite">Page {{ historyPage + 1 }} of {{ historyPages }}</span>
                <IconButton variant="tonal" icon="forward" label="Next earlier sessions" :disabled="historyPending || historyFailed || historyPage + 1 >= historyPages" @click="historyPage++" />
            </nav>
            <PageNav :pager="pager" />
        </div>
    </div>
</template>

<style scoped>
.title.fallback { color: var(--md-on-surface-variant); }
.page {
    max-width: 48rem;
    margin: 0 auto;
    padding: var(--md-space-16);
}
.container-card { list-style: none; padding: 0; margin: 0 0 var(--md-space-16); }
.parent,
.children {
    scroll-margin-top: calc(var(--title-bar-height) + var(--app-banner-height, 0px) + var(--md-space-8));
    overflow-wrap: anywhere;
}
.parent a {
    color: inherit;
}
.muted {
    color: var(--md-on-surface-variant);
}
.new-session {
    display: flex;
    flex-wrap: wrap;
    align-items: center;
    gap: var(--md-space-8);
    margin-block-end: var(--md-space-16);
}
.session-filter {
    display: flex;
    align-items: center;
    gap: var(--md-space-8);
}
.history-search {
    margin-block: var(--md-space-16);
}
.history-nav {
    display: flex;
    justify-content: center;
    flex-wrap: wrap;
    align-items: center;
    gap: var(--md-space-16);
    margin-block: var(--md-space-16);
}
.sessions,
.children ul {
    display: grid;
    grid-template-columns: minmax(0, 1fr);
    gap: var(--md-space-8);
    list-style: none;
    margin: var(--md-space-16) 0 0;
    padding: 0;
}
.children ul.child-card { display: block; margin: 0; }
.child-facts { margin: var(--md-space-4) 0 0; color: var(--md-on-surface-variant); font-size: var(--md-type-label-small-size); line-height: var(--md-type-label-small-line-height); }
.meta {
    display: flex;
    flex-wrap: wrap;
    gap: var(--md-space-4) var(--md-space-16);
    overflow-wrap: anywhere;
}
.models {
    font-family: var(--md-font-mono);
}
</style>
