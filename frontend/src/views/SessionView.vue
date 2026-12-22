<script setup lang="ts">
import IconButton from "../components/ui/IconButton.vue"
import Button from "../components/ui/Button.vue"
import ReaderShortcuts from "../components/ReaderShortcuts.vue"
import ModelPicker, {type ModelChoice} from "../components/ModelPicker.vue"
import FileDrawer from "../components/FileDrawer.vue"
import {readerShortcuts} from "../readerShortcuts"
import {splitAttachments} from "../attachments"
import {useAnswerSets, type AnswerSequence} from "../composables/useAnswerSets"
import {parseQuestionSet} from "../questions"
import AgentComposer from "../components/AgentComposer.vue"
import TranscriptEntry from "../components/ui/TranscriptEntry.vue"
import CompactionDivider from "../components/ui/CompactionDivider.vue"
import AnswerCard from "../components/ui/AnswerCard.vue"
import PastedText from "../components/ui/PastedText.vue"
import TranscriptAttachments from "../components/ui/TranscriptAttachments.vue"
import TranscriptImage from "../components/ui/TranscriptImage.vue"
import TranscriptMarkdown from "../components/TranscriptMarkdown.vue"
import TranscriptHtml from "../components/TranscriptHtml.vue"
import TranscriptHeader from "../components/TranscriptHeader.vue"
import type {CardContext, FollowShell, FollowSubagent, ImageRef} from "../protocol"
import {parseModelCommand} from '../modelCommand'
import ContextBar from "../components/ui/ContextBar.vue"
import SessionContainerCard from "../components/SessionContainerCard.vue"
import {quotaForSession} from '../quota'
import {useClock} from '../composables/useClock'
import {sessionCache} from "../components/ui/sessionCache"
import TitleBar from "../components/TitleBar.vue"
// One agent session as a readable document. Every `html` field is rendered
// and sanitised by the server; it is inserted as is.
import {computed, nextTick, onBeforeUnmount, onMounted, provide, ref, shallowRef, watch, watchPostEffect} from "vue"
import {useRoute, useRouter} from "vue-router"
import {apiFetch, Unauthorized} from "../api"
import PageNav from "../components/PageNav.vue"
import ToolCall from "../components/ToolCall.vue"
import Disclosure from "../components/ui/Disclosure.vue"
import {useEntryDetails} from "../composables/useEntryDetails"
import {readableBottom} from "../composables/readableBottom"
import {createReaderMovement} from "../composables/readerMovement"
import {rootZoom} from "../composables/rootZoom"
import {questionBlocks} from "../composables/questionBlocks"
import {answerMessages} from "../composables/answerSources"
import {usePager} from "../composables/usePager"
import {useAgentChat} from "../composables/useAgentChat"
import {useMessageDraft} from "../composables/useMessageDraft"
import {trackUnsentWork} from "../reloadDrafts"
import {useDashboard} from "../dashboard"
import type {
    MessageOutcome,
    PromptRef,
    RenderedEntry,
    RenderedSubagent,
    RenderedToolResult,
    SessionSummary,
    TranscriptView,
} from "../protocol"
import {settings} from "../settings"
import {readItem, writeItem} from "../storage"
import {recordSession} from "../recentSessions"

// The sticky header's bottom edge: below an app banner, not just its height.
const sessionContext = ref<CardContext | null>(null)
const sessionSubagents = ref<FollowSubagent[] | undefined>()
const sessionShells = ref<FollowShell[] | undefined>()
/** The session's own prompt-cache reading: the same one its pill shows on the front page. */
const cache = computed(() => sessionCache(dashboard?.state.view ?? null, sessionId.value))
const readableTop = ref(0)
const transcriptEl = ref<HTMLElement | null>(null)
const composerEl = ref<InstanceType<typeof AgentComposer> | null>(null)
const composerHeight = ref(0)
const readerControlsBottom = ref(0)
const cardConstrained = ref(false)
const agentStrip = ref<HTMLElement | null>(null)
const answerJumpSpace = ref(false)
/** The question last placed against the composer, until the reader scrolls or interacts, or another scroll starts. */
let placedQuestionKey: string | null = null
const questionKey = (question: {sourceId: string; number: string}) => `${question.sourceId}:${question.number}`
function measureComposer() {
    const previous = composerHeight.value
    const panel = composerEl.value?.$el as HTMLElement | undefined
    const composer = panel?.getBoundingClientRect()
    const edit = panel?.querySelector('.floating-button button')?.getBoundingClientRect()
    // Body padding already reserves the safe area beneath the fixed composer.
    const bodyPadding = (parseFloat(getComputedStyle(document.body).paddingBottom) || 0) * rootZoom()
    composerHeight.value = composer?.height ? Math.max(0, composer.height - bodyPadding) : edit?.height ?? 0
    const bottom = edit ?? (composer?.height ? composer : agentStrip.value?.getBoundingClientRect())
    readerControlsBottom.value = bottom ? Math.max(bodyPadding, window.innerHeight - bottom.top) : bodyPadding
    // A placed question ends at the composer's top edge; the composer can resize
    // after placement (the question's rendered body arrives later), so place it again.
    const key = placedQuestionKey
    if (key !== null && composerHeight.value !== previous) void nextTick(() => {
        const index = answerSet.value?.questions.findIndex(question => questionKey(question) === key) ?? -1
        if (placedQuestionKey === key && index >= 0) void showQuestion(index)
    })
}
const pager = usePager(
    () => readableTop.value,
    // The bottom spacer lets a short final reply start below the header; page
    // turns end where the transcript does, not inside that blank room.
    () => transcriptEl.value
        ? document.documentElement.scrollHeight - (transcriptEl.value.getBoundingClientRect().bottom + window.scrollY)
        : 0,
)
const eink = computed(() => settings.displayProfile === "eink")
/** E-ink: live entries wait here until the reader taps the notice. */
const pending = ref<RenderedEntry[]>([])
let quickJumpOpener: ((origin: HTMLElement | null) => void) | null = null
function openJump(origin: HTMLElement | null = document.activeElement as HTMLElement | null) {
    quickJumpOpener?.(origin)
}
provide("quick-jump", {
    prompts: () => jumpPrompts.value,
    select: (target: string) => selectJump(target),
    register: (opener: ((origin: HTMLElement | null) => void) | null) => { quickJumpOpener = opener },
})
const shortcutsOpen = ref(false)
const shortcutsOrigin = ref<HTMLElement | null>(null)
function openShortcuts(origin: HTMLElement | null = document.activeElement as HTMLElement | null) {
    shortcutsOrigin.value = origin
    shortcutsOpen.value = true
}
provide("open-shortcuts", openShortcuts)
function restoreShortcutsFocus(event: Event) {
    event.preventDefault()
    shortcutsOrigin.value?.focus({preventScroll: true})
}
function jumpKey(event: KeyboardEvent) {
    const target = event.target
    if (event.defaultPrevented || event.isComposing || event.keyCode === 229 || event.ctrlKey || event.metaKey || event.altKey ||
        document.querySelector('[role="dialog"], [role="menu"], dialog[open]') ||
        (target instanceof HTMLElement && (target.isContentEditable || !!target.closest('input:not([type="radio"]):not([type="checkbox"]), textarea, select, [contenteditable]:not([contenteditable="false"])')))) return
    const shortcut = readerShortcuts.find(item => item.key === event.key && "action" in item)
    if (!shortcut || !("action" in shortcut)) return
    // The message field stays editable while chat is unavailable (only Send is disabled).
    if (shortcut.action === "message" && (!composerEl.value || sending.value || awaiting.value)) return
    if (shortcut.action === "answers" && (!composerEl.value || !answerSet.value || !transcript.value?.chat?.available || sending.value || awaiting.value)) return
    event.preventDefault()
    switch (shortcut.action) {
        case "jump": openJump(); break
        case "message": void composerEl.value?.focusMessage(); break
        case "answers": if (answerSet.value) void composerEl.value?.openAnswers(); break
        case "help": openShortcuts(); break
    }
}

const route = useRoute()
const router = useRouter()
const prefix = computed(() => String(route.params.prefix))
const agent = computed(() => String(route.params.agent))
const sessionId = computed(() => String(route.params.sessionId))
watch([prefix, agent, sessionId], ([prefix, agent, id]) => recordSession({prefix, agent, id}), {immediate: true})
/** Set on the subagent route: this view then shows that subagent's transcript. */
const agentId = computed(() =>
    route.params.agentId === undefined ? null : String(route.params.agentId),
)
const sessionApi = computed(() => `/api/repos/${encodeURIComponent(prefix.value)}/sessions/${encodeURIComponent(agent.value)}/${encodeURIComponent(sessionId.value)}`)
type ImageLocation = Pick<ImageRef, "offset" | "block" | "digest" | "nested">
function imageUrl(image: ImageLocation): string {
    const base = `${sessionApi.value}/images/${image.offset}/${image.block}/${image.digest}`
    const params = new URLSearchParams()
    if (agentId.value) params.set("subagent", agentId.value)
    if (image.nested != null) params.set("nested", String(image.nested))
    const query = params.toString()
    return query ? `${base}?${query}` : base
}
const viewerImageUrl = computed(() => {
    const value = route.query.image
    if (typeof value !== 'string') return undefined
    const parts = /^(\d{1,15})\.(\d{1,8})\.([0-9a-f]{64})(?:\.(\d{1,8}))?$/.exec(value)
    if (!parts) return undefined
    return imageUrl({offset: Number(parts[1]), block: Number(parts[2]), digest: parts[3]!, nested: parts[4] === undefined ? undefined : Number(parts[4])})
})
function imageTarget(image: ImageRef) {
    const {file: _file, attachment: _attachment, line: _line, mode: _mode, ...query} = route.query
    return {query: {...query, image: [image.offset, image.block, image.digest, image.nested].filter(value => value != null).join('.')}, hash: route.hash}
}
function openImage(event: MouseEvent, image: ImageRef) {
    if (event.defaultPrevented || event.button !== 0 || event.metaKey || event.ctrlKey || event.altKey || event.shiftKey) return
    event.preventDefault()
    void router.push(imageTarget(image))
}
const sessionRef = computed(() => ({
    prefix: prefix.value,
    agent: agent.value,
    sessionId: sessionId.value,
}))

const transcript = ref<TranscriptView | null>(null)
const latestModel = computed(() => {
    const entries = transcript.value?.entries ?? []
    const entry = [...entries].reverse().find(item => 'model' in item && item.model)
    const model = entry && 'model' in entry ? entry.model : transcript.value?.models.at(-1)
    if (!model) return null
    return model.match(/(?:^|[-/])(opus|sonnet|haiku|fable)(?:[-/]|$)/i)?.[1]?.toLowerCase() ?? model
})
/** Cursor of the first loaded entry: older entries exist while above zero. */
const olderStart = ref(0)
/** Every typed prompt of the session, from the tail page. */
const sessionPrompts = ref<PromptRef[]>([])
const loadingOlder = ref(false)
const olderFailed = ref(false)
const answerSessionKey = computed(() => JSON.stringify([prefix.value, agent.value, sessionId.value, agentId.value]))
const loadedAnswerSession = ref("")
const error = ref<string | null>(null)
const attachments = ref<File[]>([])
trackUnsentWork(computed(() => attachments.value.length > 0))
const dashboard = useDashboard()
const agentStateAge = computed(() => {
    if (agentId.value !== null) return null
    const repo = dashboard?.state.view?.repos.find(repo => repo.prefix === prefix.value)
    const session = repo?.containers.flatMap(container => container.card?.sessions ?? [])
        .find(session => session.agent === agent.value && session.session_id === sessionId.value)
    // Transcript and front-page updates arrive independently; never display
    // another session's age, or an age from before this state changed.
    return session?.state === transcript.value?.agent_state ? session?.state_age_seconds ?? null : null
})
const modelOutcome = ref<ModelChangeOutcome | null>(null)
const requestingModel = ref(false)
const modelDeferred = computed(() => modelOutcome.value?.code === 'model_deferred')
const modelBlocked = computed(() => requestingModel.value || modelDeferred.value || modelOutcome.value?.code === 'model_awaiting')
const chatAvailable = computed(() => dashboard?.state.connected !== false && !!transcript.value?.chat?.available && !modelBlocked.value)
const modelRequestAvailable = computed(() => dashboard?.state.connected !== false && agentId.value === null && agent.value === 'claude' && !requestingModel.value && modelOutcome.value?.code !== 'model_awaiting' && (!!transcript.value?.chat?.available || transcript.value?.chat?.code === 'waiting_at_dialog'))
function canSendModelControl(text: string) {
    const command = parseModelCommand(text)
    return modelRequestAvailable.value && command !== null && command.kind !== 'invalid'
}
const chatReason = computed(() => dashboard?.state.connected === false ? 'Not connected — reconnecting…' : modelBlocked.value ? modelOutcome.value?.message || 'Requesting model change…' : transcript.value?.chat?.message || 'Messaging is unavailable.')
const chatChecking = computed(() => dashboard?.state.connected === false || transcript.value?.chat?.code === 'checking')
const chat = useAgentChat(
    () => chatAvailable.value && agentId.value === null,
    async text => {
        if (attachments.value.length) {
            const form = new FormData()
            form.append('text', text)
            for (const file of attachments.value) form.append('files', file)
            const path = `/api/repos/${transcriptPath.value}/messages`
            const request = new Request(new URL(path, location.href), {method: 'POST', body: form})
            const body = await request.blob()
            const limit = dashboard?.state.uploads?.max_request_mib
            if (limit !== undefined && body.size > limit * 1048576) throw new Error('Files and message exceed request size limit')
            return apiFetch<MessageOutcome>(path, {method: 'POST', body, headers: {'Content-Type': request.headers.get('Content-Type')!}})
        }
        return apiFetch<MessageOutcome>(`/api/repos/${transcriptPath.value}/messages`, {
            method: "POST", headers: {"Content-Type": "application/json"}, body: JSON.stringify({text}),
        })
    },
)
const {draft, sending, awaiting, error: sendError, status: sendStatus, send: sendMessage} = chat
useMessageDraft(() => ({prefix: prefix.value, agent: agent.value, session_id: sessionId.value, message_id: null}), draft, chat.draftSaved, dashboard)
const chatDisabled = computed(() => agentId.value === null && transcript.value?.chat?.code === "permission_denied")
interface ModelChangeOutcome extends MessageOutcome {model: string | null; request_id?: string | null; last_confirmed_model?: string | null}
const modelNotice = ref("")
const modelFeedback = computed(() => modelNotice.value || modelOutcome.value?.message || "")
const modelPickerOpen = ref(false)
const modelChoices = ref<ModelChoice[]>([])
const loadingModelChoices = ref(false)
watch(modelPickerOpen, async (open, _, onCleanup) => {
    modelChoices.value = []
    loadingModelChoices.value = open
    if (!open) return
    const controller = new AbortController()
    onCleanup(() => controller.abort())
    try {
        const result = await apiFetch<{choices: ModelChoice[]}>(`/api/repos/${transcriptPath.value}/model-choices`, {cache: 'no-store', signal: controller.signal})
        if (!controller.signal.aborted) modelChoices.value = result.choices
    } catch { /* The identifier field is still available without a choice list. */ }
    finally { if (!controller.signal.aborted) loadingModelChoices.value = false }
})
const modelPickerEligible = computed(() => modelRequestAvailable.value && !chat.busy.value)
let modelPickerOrigin: HTMLElement | null = null
let bareModelDraft: string | null = null
function openModelPicker(origin: HTMLElement | null = document.activeElement as HTMLElement | null, commandDraft: string | null = null) {
    if (!modelPickerEligible.value) return
    modelPickerOrigin = origin
    bareModelDraft = commandDraft
    modelPickerOpen.value = true
}
async function selectModelFromPicker(model: string) {
    if (!modelPickerEligible.value) return
    const commandDraft = bareModelDraft
    const session = answerSessionKey.value
    if (await requestModelChange(model) && commandDraft !== null && session === answerSessionKey.value && draft.value === commandDraft) draft.value = ''
}
function restoreModelPickerFocus(event: Event) {
    const origin = modelPickerOrigin
    modelPickerOrigin = null
    if (origin?.isConnected && origin.getClientRects().length && getComputedStyle(origin).visibility !== 'hidden') {
        event.preventDefault()
        origin.focus({preventScroll: true})
    } else if (composerEl.value) {
        event.preventDefault()
        void composerEl.value.focusMessage()
    }
}
watch(modelPickerEligible, eligible => { if (!eligible) modelPickerOpen.value = false })
watch(answerSessionKey, () => { modelPickerOpen.value = false }, {flush: 'sync'})
let modelGeneration = 0
type ModelAttempt = {model: string; replaces: string | null; request_id: string}
let retryModelAttempt: ModelAttempt | null = null
watch(answerSessionKey, () => {
    modelGeneration++
    retryModelAttempt = null
    modelNotice.value = ""
    modelOutcome.value = null
    requestingModel.value = false
}, {flush: "sync"})

const MODEL_POLL_PENDING_MS = 2000
const MODEL_POLL_IDLE_MS = 20000
const modelChangeUrl = () => `/api/repos/${transcriptPath.value}/model-change`
async function requestModelChange(model: string): Promise<boolean> {
    if (!modelRequestAvailable.value || chat.busy.value) return false
    const generation = ++modelGeneration
    const replaces = modelDeferred.value ? modelOutcome.value?.request_id ?? null : null
    // Keep an ambiguous HTTP attempt's ID on retry, even if polling has since
    // learned about its pending request. Never generate a fresh ID for a replay.
    const previous = retryModelAttempt
    const attempt = previous?.model === model ? previous : {
        model, replaces,
        request_id: Date.now().toString(16).padStart(12, '0') +
            Array.from(crypto.getRandomValues(new Uint8Array(10)), byte => byte.toString(16).padStart(2, '0')).join(''),
    }
    requestingModel.value = true
    modelNotice.value = ""
    try {
        const result = await apiFetch<ModelChangeOutcome>(modelChangeUrl(), {
            method: "POST", headers: {"Content-Type": "application/json"}, body: JSON.stringify(attempt),
        })
        if (generation !== modelGeneration) return false
        retryModelAttempt = null
        if (result.request_id !== attempt.request_id) {
            modelNotice.value = result.message
            return false
        }
        modelOutcome.value = result
        return ['model_deferred', 'model_awaiting', 'model_confirmed', 'model_cancelled'].includes(result.code)
    } catch {
        if (generation === modelGeneration) {
            retryModelAttempt = attempt
            modelNotice.value = 'The model request could not be verified. Retrying this selection will reuse the same request.'
        }
        return false
    } finally {
        if (generation === modelGeneration) requestingModel.value = false
    }
}

async function cancelModelChange() {
    const requestId = modelOutcome.value?.request_id
    if (!modelDeferred.value || !requestId || requestingModel.value) return
    const generation = ++modelGeneration
    requestingModel.value = true
    modelNotice.value = ''
    try {
        const result = await apiFetch<ModelChangeOutcome>(`${modelChangeUrl()}?request_id=${encodeURIComponent(requestId)}`, {method: 'DELETE'})
        if (generation === modelGeneration) {
            if (result.code === 'model_conflict') modelNotice.value = result.message
            else modelOutcome.value = result
        }
    } catch {
        if (generation === modelGeneration) modelNotice.value = 'The pending model change could not be cancelled.'
    } finally {
        if (generation === modelGeneration) requestingModel.value = false
    }
}

watch([answerSessionKey, () => transcript.value?.chat?.code, () => dashboard?.state.connected], ([, code, connected], _, onCleanup) => {
    if (agentId.value !== null || agent.value !== 'claude' || !code || ['permission_denied', 'no_live_session'].includes(code) || connected === false) return
    // A pending change (possibly from another device) is followed closely; an idle
    // session is checked only now and then, and a hidden page not at all.
    let stopped = false
    let inFlight = false
    let timer: ReturnType<typeof setTimeout> | undefined
    const pending = () => requestingModel.value || ['model_deferred', 'model_awaiting'].includes(modelOutcome.value?.code ?? '')
    function schedule() {
        clearTimeout(timer)
        timer = undefined
        if (stopped || inFlight || document.visibilityState === 'hidden') return
        timer = setTimeout(poll, pending() ? MODEL_POLL_PENDING_MS : MODEL_POLL_IDLE_MS)
    }
    function visibility() {
        if (document.visibilityState === 'hidden') schedule()
        else if (!inFlight) void poll()
    }
    const stopPendingWatch = watch(pending, schedule)
    document.addEventListener('visibilitychange', visibility)
    async function poll() {
        clearTimeout(timer)
        timer = undefined
        inFlight = true
        const generation = modelGeneration
        try {
            if (!requestingModel.value) {
                const result = await apiFetch<ModelChangeOutcome>(modelChangeUrl(), {cache: 'no-store'})
                if (!stopped && generation === modelGeneration && !requestingModel.value) {
                    if (result.code === 'model_idle' && ['model_deferred', 'model_awaiting'].includes(modelOutcome.value?.code ?? '')) {
                        modelNotice.value = 'The model change request was lost. Check the terminal before retrying; the change may already have been sent.'
                    }
                    modelOutcome.value = result
                }
            }
        } catch { /* The host still enforces the send gate while disconnected. */ }
        inFlight = false
        schedule()
    }
    void poll()
    onCleanup(() => {
        stopped = true
        clearTimeout(timer)
        stopPendingWatch()
        document.removeEventListener('visibilitychange', visibility)
    })
})
const thinking = computed(() => settings.showThinking)
const parentTitle = ref("Parent session")
const updatedTitle = ref<Pick<SessionSummary, "title" | "title_is_fallback"> | null>(null)
const sessionContainer = ref<string | null>(null)
const summaryLoaded = ref(false)
const liveTitle = computed(() => {
    const repo = dashboard?.state.view?.repos.find(row => row.prefix === prefix.value)
    const candidates = repo?.containers.flatMap(container => (container.card?.sessions ?? [])
        .filter(session => session.agent === agent.value && session.session_id === sessionId.value)) ?? []
    return candidates.length === 1 ? candidates[0]?.title : null
})
const quotaClock = useClock()
const sessionQuota = computed(() => quotaForSession(dashboard?.state.view, prefix.value, agent.value, sessionId.value, quotaClock.value))
function refreshSessionQuota(complete: (error: string | null) => void) {
    if (dashboard) return dashboard.refreshQuota(complete)
    complete('Quota unavailable')
    return () => {}
}
const fileContainer = ref<string | null>(null)
function openContainerFile(event: MouseEvent) {
    if (event.button !== 0 || event.metaKey || event.ctrlKey || event.altKey || event.shiftKey) return
    const link = event.target instanceof Element ? event.target.closest<HTMLAnchorElement>('a[data-container-file][data-container]') : null
    if (!link) return
    event.preventDefault()
    if (loadedAnswerSession.value !== answerSessionKey.value) return
    fileContainer.value = link.dataset.container!
    const {line: _line, image: _image, attachment: _attachment, mode: _mode, ...query} = route.query
    const {line, mode} = link.dataset
    void router.push({query: {...query, file: link.dataset.containerFile!, ...(line ? {line} : {}), ...(mode === 'preview' ? {mode} : {})}, hash: route.hash})
}
const crumbs = computed(() => [
    {label: "JailBee", to: {name: "front"}},
    {label: prefix.value, to: {name: "repo", params: {prefix: prefix.value}}},
    ...(sessionContainer.value ? [{label: sessionContainer.value, to: {name: "container", params: {name: sessionContainer.value}}}]
        : summaryLoaded.value ? [] : [{label: "Loading…", to: null}]),
    ...(agentId.value === null ? [] : [{label: updatedTitle.value?.title ?? parentTitle.value, to: {name: "session", params: sessionRef.value}}]),
])
const title = computed(() => (agentId.value === null ? updatedTitle.value?.title : null)
    ?? transcript.value?.title ?? (error.value ? (agentId.value === null ? "Session" : "Subagent") : "Loading…"))
const fallbackTitle = computed(() => (agentId.value === null ? updatedTitle.value?.title_is_fallback : null)
    ?? transcript.value?.title_is_fallback ?? true)

/** Tool results and subagent refs, by the call they belong to. */
const byCall = computed(() => {
    const results = new Map<string, RenderedToolResult>()
    const subagents = new Map<string, RenderedSubagent[]>()
    const calls = new Set<string>()
    for (const e of transcript.value?.entries ?? []) {
        if (e.kind === "tool_call") calls.add(e.call_id)
        else if (e.kind === "tool_result") results.set(e.call_id, e)
        else if (e.kind === "subagent") {
            subagents.set(e.call_id, [...(subagents.get(e.call_id) ?? []), e])
        }
    }
    return {results, subagents, calls}
})

function mergeEntries(current: RenderedEntry[], incoming: RenderedEntry[]): RenderedEntry[] {
    const entries = new Map(current.map(entry => [entry.id, entry]))
    for (const entry of incoming) {
        if (entry.kind === 'queued' && entry.removed) entries.delete(entry.id)
        else entries.set(entry.id, entry)
    }
    const all = [...entries.values()]
    return [...all.filter(entry => entry.kind !== 'queued'), ...all.filter(entry => entry.kind === 'queued')]
}

function visibleEntries(entries: RenderedEntry[], calls: Set<string>): RenderedEntry[] {
    return mergeEntries([], entries).filter((e) => {
        if (e.kind === "thinking") return thinking.value
        if (e.kind === "tool_result" || e.kind === "subagent") return !calls.has(e.call_id)
        return true
    })
}

/** The entries shown in the flow: results and subagents fold into their call. */
const shown = computed(() => visibleEntries(transcript.value?.entries ?? [], byCall.value.calls))

function formatTimestamp(value: string | null) {
    if (!value) return null
    const date = new Date(value)
    if (Number.isNaN(date.getTime())) return null
    return {
        day: `${date.getFullYear()}-${date.getMonth()}-${date.getDate()}`,
        date: date.toLocaleDateString(undefined, {weekday: 'short', year: 'numeric', month: 'short', day: 'numeric'}),
        time: date.toLocaleTimeString(undefined, {hour: '2-digit', minute: '2-digit', hour12: false}),
        full: date.toLocaleString(undefined, {dateStyle: 'full', timeStyle: 'medium'}),
    }
}

const timeline = computed(() => {
    let previousDay: string | undefined
    let assistantStarted = false
    return shown.value.map(entry => {
        const stamp = formatTimestamp(entry.timestamp)
        const divider = stamp && stamp.day !== previousDay ? stamp.date : null
        if (stamp) previousDay = stamp.day
        if (entry.kind === 'user' && !entry.meta) assistantStarted = false
        const agentEntry = entry.kind === 'assistant' || entry.kind === 'thinking' || entry.kind === 'tool_call'
        const turnStart = agentEntry && !assistantStarted
        if (agentEntry) assistantStarted = true
        return {entry, stamp, divider, turnStart}
    })
})
function textOf(html: string): string {
    const node = document.createElement("template")
    node.innerHTML = html
    return (node.content.textContent ?? "").replace(/\s+/g, " ").trim()
}
function firstLineOf(html: string): string {
    const node = document.createElement("template")
    node.innerHTML = html
    return (node.content.textContent ?? "").split("\n").map(line => line.replace(/\s+/g, " ").trim()).find(Boolean) ?? ""
}
/** What the jump list shows for a live prompt: its typed text, else a paste's first line, else the answers, else an image. */
function promptText(e: RenderedEntry): string {
    if (e.kind !== "user") return "(empty prompt)"
    const typed = textOf(e.html)
    if (typed) return typed
    const pasted = (e.pasted ?? []).map(firstLineOf).find(Boolean)
    if (pasted) return pasted
    if (e.answers?.length) return e.answers.map(a => `Q${a.number}: ${a.value}`).join(", ")
    return e.image ? "Image" : "(empty prompt)"
}
/** The jump list: the session's prompts, then any that arrived live since. */
const jumpPrompts = computed(() => {
    const listed = new Set(sessionPrompts.value.map(prompt => prompt.id))
    const live = shown.value.filter(e => e.kind === "user" && !e.meta && !listed.has(e.id)).map(e => ({id: e.id, text: promptText(e)}))
    return [...sessionPrompts.value, ...live]
})
const pendingVisible = computed(() => {
    const calls = new Set([...transcript.value?.entries ?? [], ...pending.value]
        .filter((e) => e.kind === "tool_call").map((e) => e.call_id))
    return visibleEntries(pending.value, calls)
})

const latestAnswer = computed(() => {
    const entries = transcript.value?.entries ?? []
    for (let i = entries.length - 1; i >= 0; i--) {
        if (entries[i].kind === "assistant") return entries[i].id
    }
    return null
})

interface AnswerEcho {id: number; text: string; session: string; previousUsers: string[]}
const echoStorageKey = 'jailbee.answerEchoes'
function savedEchoes(): AnswerEcho[] {
    try {
        const value: unknown = JSON.parse(readItem(echoStorageKey) ?? '[]')
        return Array.isArray(value) ? value.filter((item): item is AnswerEcho => !!item && typeof item === 'object' &&
            typeof item.id === 'number' && typeof item.text === 'string' && typeof item.session === 'string' &&
            Array.isArray(item.previousUsers) && item.previousUsers.every((id: unknown) => typeof id === 'string')).slice(-100) : []
    } catch { return [] }
}
const answerEchoes = ref<AnswerEcho[]>(savedEchoes())
let nextEchoId = Math.max(-1, ...answerEchoes.value.map(item => item.id)) + 1
function persistEchoes() { writeItem(echoStorageKey, JSON.stringify(answerEchoes.value.slice(-100))) }
const normalizeEcho = (text: string) => text.replace(/\t/g, '    ').trim()
const answerSources = computed(() => {
    if (agentId.value !== null || loadedAnswerSession.value !== answerSessionKey.value) return []
    const messages = answerMessages([...transcript.value?.entries ?? [], ...pending.value])
    const echoes = new Set<string>()
    for (const sent of answerEchoes.value.filter(sent => sent.session === answerSessionKey.value)) {
        const echo = messages.find(source => source.kind === 'user' && !sent.previousUsers.includes(source.id) && !echoes.has(source.id) && normalizeEcho(splitAttachments(source.text.trim()).text) === sent.text)
        if (echo) echoes.add(echo.id)
    }
    // The completion snapshot, not its transcript echo, owns an answer send's sources.
    return messages.map(source => echoes.has(source.id) ? {...source, kind: undefined, text: ''} : source)
})
const answerSets = useAnswerSets(
    () => ({prefix: prefix.value, agent: agent.value, session: sessionId.value}),
    () => answerSources.value,
    (session, sources) => dashboard?.dismissSessionQuestions(session.prefix, session.agent, session.session, sources),
    dashboard,
)
const {sequence: answerSequence, hasNewer: newerAnswerMessage, openQuestion} = answerSets
const answerSet = computed(() => agentId.value === null && loadedAnswerSession.value === answerSessionKey.value ? answerSequence.value?.set ?? null : null)
let builtAnswers: {sequence: AnswerSequence; session: string} | null = null
function captureAnswers(indices: number[]) {
    const sequence = answerSequence.value
    builtAnswers = sequence ? {sequence: {set: {questions: indices.map(index => sequence.set.questions[index]!).map(question => ({...question, options: question.options.map(option => ({...option}))}))}, answers: indices.map(index => ({...sequence.answers[index]!})), sourceIds: [...sequence.sourceIds]}, session: answerSessionKey.value} : null
}
async function sendFreeMessage(text: string) {
    const sourceSession = answerSessionKey.value
    const files = attachments.value
    const command = files.length ? null : parseModelCommand(text)
    if (command?.kind === 'picker') {
        if (modelPickerEligible.value) openModelPicker(undefined, draft.value)
        else modelNotice.value = modelBlocked.value ? chatReason.value : 'Changing models is unavailable for this session.'
        return
    }
    if (command) {
        if (command.kind === 'invalid') {
            modelNotice.value = "Enter /model followed by one valid model identifier."
        } else {
            const commandDraft = draft.value
            const draftCommand = parseModelCommand(commandDraft)
            if (await requestModelChange(command.model) && sourceSession === answerSessionKey.value && draft.value === commandDraft && draftCommand?.kind === 'switch' && draftCommand.model === command.model) draft.value = ''
        }
        return
    }
    const sourcesAtSend = answerSequence.value?.sourceIds.slice() ?? []
    if (await sendMessage(text, !!files.length) && sourceSession === answerSessionKey.value) {
        if (attachments.value === files) attachments.value = []
        composerEl.value?.freeMessageDelivered(sourcesAtSend)
        composerEl.value?.resetExclusion()
        await nextTick()
        composerEl.value?.openDeferredAnswers()
        await jump("end")
    }
}
async function sendAnswers(text: string) {
    const built = builtAnswers
    const sent = built && answerSets.snapshotForSend(built.sequence)
    if (!built || !sent) return
    const echo = {id: nextEchoId++, text: normalizeEcho(text), session: answerSessionKey.value, previousUsers: answerMessages([...transcript.value?.entries ?? [], ...pending.value]).filter(source => source.kind === 'user').map(source => source.id)}
    answerEchoes.value.push(echo)
    const files = attachments.value
    const sentDraft = draft.value
    const sourcesAtSend = answerSequence.value?.sourceIds.slice() ?? []
    const delivered = await sendMessage(text, !!files.length)
    if (!delivered) answerEchoes.value = answerEchoes.value.filter(item => item.id !== echo.id)
    else { answerEchoes.value = answerEchoes.value.slice(-100); persistEchoes() }
    if (delivered && built.session === answerSessionKey.value) {
        if (attachments.value === files) attachments.value = []
        if (draft.value === sentDraft) draft.value = ''
        answerSets.complete(sent)
        if (sentDraft.trim()) composerEl.value?.freeMessageDelivered(sourcesAtSend)
        composerEl.value?.resetExclusion()
        if (builtAnswers === built) {
            builtAnswers = null
        }
        await nextTick()
        composerEl.value?.openDeferredAnswers()
        if (!await jump("end")) return
        if (answerSet.value) await composerEl.value?.focusAnswersAfterDelivery()
        else await composerEl.value?.focusMessageAfterDelivery()
    }
}
let queuedQuestion: number | null = null
const shownAnswerSets = new Set<string>()
function showNewAnswerSet(index: number) {
    const sequence = answerSequence.value
    const keys = sequence?.sourceIds.map(source => JSON.stringify([answerSessionKey.value, source])) ?? []
    if (!sequence || !keys.length) return
    // An untouched earlier set is no reason to stay quiet about a newer one.
    const touched = new Set(sequence.set.questions.filter((_question, i) => sequence.answers[i]!.value !== "" || sequence.answers[i]!.note !== "").map(question => question.sourceId))
    const alreadyShown = keys.every(key => shownAnswerSets.has(key)) || sequence.sourceIds.some((source, i) => touched.has(source) && shownAnswerSets.has(keys[i]!))
    keys.forEach(key => shownAnswerSets.add(key))
    // A merge extends the set already being edited; it is not a new arrival.
    // An arrival shows its own first question, not an untouched earlier set's.
    if (!alreadyShown) void showQuestion(Math.max(index, sequence.set.questions.findIndex(question => !question.older)))
}
let highlighted: HTMLElement[] = []
function clearQuestionHighlight() {
    highlighted.forEach(el => { el.classList.remove("question-highlight"); el.querySelectorAll('.question-option-selected').forEach(option => option.classList.remove('question-option-selected')) })
    highlighted = []
    placedQuestionKey = null
}
function sourceQuestionBlocks(question: NonNullable<typeof answerSet.value>['questions'][number]): HTMLElement[] {
    const message = answerSources.value.find(source => source.id === question.sourceId)
    const sourceSet = message && parseQuestionSet(message.text)
    if (!message || !sourceSet) return []
    const documents = message.entries.flatMap(id => {
        const prose = document.getElementById(entryDomId(id))?.querySelector('.prose')
        return prose ? [prose] : []
    })
    return questionBlocks(documents, sourceSet, question.sourceIndex)
}

async function showQuestion(index: number, place = true, intent?: () => boolean): Promise<boolean> {
    if (!positionReady) { queuedQuestion = index; return false }
    const question = answerSet.value?.questions[index]
    if (!question) return false
    const current = place ? intent ?? beginJump() : null
    const view = transcript.value
    if (pending.value.some(entry => (entry.message_id ?? entry.id) === question.sourceId)) await applyPending()
    if (unmounted || transcript.value !== view || (current && !current())) return false
    const placed = placedQuestionKey
    clearQuestionHighlight()
    if (!place) placedQuestionKey = placed
    highlighted = sourceQuestionBlocks(question)
    const blocks = highlighted
    const target = blocks[0]
    if (!target) return false
    highlighted.forEach(el => el.classList.add("question-highlight"))
    const selected = answerSequence.value?.answers[index]
    if (selected && !selected.other) markQuestionOption(selected.value)
    if (!place) return true
    following.value = false
    answerJumpSpace.value = false
    await nextTick()
    if (!current?.() || highlighted !== blocks) return false
    measureComposer()
    await nextTick()
    if (!current() || highlighted !== blocks) return false
    const top = target.getBoundingClientRect().top + window.scrollY
    const bottom = blocks[blocks.length - 1]!.getBoundingClientRect().bottom + window.scrollY
    const lineHeight = parseFloat(getComputedStyle(target).lineHeight) || parseFloat(getComputedStyle(target).fontSize) * 1.5
    const visibleBottom = readableBottom() - lineHeight
    const destination = Math.max(0, bottom - top > visibleBottom - readableTop.value
        ? top - readableTop.value
        : bottom - visibleBottom)
    // Only tall/near-end questions need more room than the normal composer clearance.
    answerJumpSpace.value = destination > document.documentElement.scrollHeight - window.innerHeight + 1
    await nextTick()
    if (!current?.() || highlighted !== blocks) return false
    scrollProgrammatically(() => eink.value ? pager.goToPosition(destination) : window.scrollTo(0, destination), false, destination)
    placedQuestionKey = questionKey(question)
    return true
}

watchPostEffect(() => {
    // Mark only live options, not closed sources that happen to share a number.
    const transcript = transcriptEl.value
    const visible = composerEl.value?.visibleQuestion() != null
    const questions = answerSet.value?.questions ?? []
    const entries = transcript?.querySelectorAll('[data-answer-option]') ?? []
    entries.forEach(option => option.removeAttribute('data-answer-option'))
    if (visible) questions.forEach(question => sourceQuestionBlocks(question).forEach(block => {
        block.querySelectorAll('[data-question-option]').forEach(option => option.setAttribute('data-answer-option', ''))
    }))
})

function chooseTranscriptOption(event: MouseEvent) {
    if (composerEl.value?.visibleQuestion() == null || !(event.target instanceof Element) || event.target.closest('a')) return
    const option = event.target.closest<HTMLElement>('[data-question-option]')
    const value = option?.dataset.questionOption
    if (!option || !value || !transcriptEl.value?.contains(option)) return
    const questions = answerSet.value?.questions ?? []
    for (const [index, question] of questions.entries()) {
        if (sourceQuestionBlocks(question).some(block => block.contains(option))) {
            composerEl.value.chooseTranscriptOption(index, value)
            return
        }
    }
}

async function chooseQuestionOption(index: number, value: string) {
    if (!await showQuestion(index, false)) return
    markQuestionOption(value)
}

function markQuestionOption(value: string) {
    for (const block of highlighted) {
        block.querySelectorAll<HTMLElement>('[data-question-option]').forEach(option => {
            option.classList.toggle('question-option-selected', option.dataset.questionOption === value)
        })
    }
}

const atTranscriptEnd = ref(false)
const following = ref(false)
let lastScrollY = window.scrollY
let programmaticScroll = false
type EndScroll = 'instant' | 'jump' | 'follow'
/** The programmatic scroll in flight targets the end, not a jump to content. */
let scrollingToEnd = false
let scrollFrame: number | undefined
const unseenMessages = ref(new Set<string>())
const autoFollow = computed(() => eink.value ? settings.einkFollow : settings.followNewMessages)
const SCROLL_STABLE_FRAMES = 3
const SCROLL_MAX_FRAMES = 120
function messageIds(entries: RenderedEntry[]) {
    return entries.filter(entry => entry.kind === 'user' || entry.kind === 'assistant' || entry.kind === 'queued' || entry.kind === 'compaction').map(entry => entry.message_id ?? entry.id)
}
const followCount = computed(() => new Set([...unseenMessages.value, ...messageIds(pendingVisible.value)]).size)
const followLabel = computed(() => `Jump to end${!following.value ? ', following paused' : ''}${followCount.value ? `, ${followCount.value} new ${followCount.value === 1 ? 'message' : 'messages'}` : ''}`)

function measureVisibility() {
    const content = transcriptEl.value?.getBoundingClientRect()
    atTranscriptEnd.value = !!content && content.bottom <= readableBottom() + 1
    if (atTranscriptEnd.value && pending.value.length === 0) unseenMessages.value.clear()
}

let positionReady = false
let jumpGeneration = 0
let deferredPrefetch = false

function prefetchOlder() {
    // Older entries load ahead of the reader; e-ink pages use the button.
    if (!positionReady || eink.value || olderStart.value <= 0 || loadingOlder.value || olderFailed.value
        || window.scrollY >= window.innerHeight || loadedAnswerSession.value !== answerSessionKey.value) return
    if (readerMovement.active()) deferredPrefetch = true
    else void loadOlder()
}

function onScroll() {
    measureVisibility()
    prefetchOlder()
    if (!programmaticScroll) {
        placedQuestionKey = null
        if (atTranscriptEnd.value) {
            answerJumpSpace.value = false
            following.value = true
        }
        else if (window.scrollY < lastScrollY) following.value = false
    }
    lastScrollY = window.scrollY
}

const readerMovement = createReaderMovement({
    read: () => window.scrollY,
    write: y => window.scrollTo(0, y),
    request: callback => requestAnimationFrame(callback),
    cancel: id => cancelAnimationFrame(id),
    now: () => performance.now(),
})

watch(() => [settings.readerSpeed, settings.displayProfile], () => {
    if (settings.readerSpeed === 'off' || eink.value) readerMovement.finish()
}, {flush: 'sync'})
const reducedMotion = window.matchMedia?.('(prefers-reduced-motion: reduce)')
const onReducedMotion = () => { if (reducedMotion?.matches) readerMovement.finish() }

function invalidateJump() {
    jumpGeneration++
    deferredPrefetch = false
    placedQuestionKey = null
    finishProgrammaticScroll()
}

/** A new intent takes over even while its destination is still loading. */
function beginJump() {
    invalidateJump()
    const generation = jumpGeneration
    const view = transcript.value
    const session = answerSessionKey.value
    return () => generation === jumpGeneration && transcript.value === view && answerSessionKey.value === session
}

function finishProgrammaticScroll() {
    readerMovement.cancel()
    if (scrollFrame !== undefined) cancelAnimationFrame(scrollFrame)
    scrollFrame = undefined
    programmaticScroll = false
    scrollingToEnd = false
}

/** Scroll events are asynchronous, and smooth scrolling can span many frames. */
function scrollProgrammatically(scroll: () => void, followAtDestination = false, target?: number, end?: EndScroll) {
    const retarget = end === 'follow' && target !== undefined && !eink.value && scrollingToEnd
    if (!retarget) finishProgrammaticScroll()
    else if (scrollFrame !== undefined) {
        cancelAnimationFrame(scrollFrame)
        scrollFrame = undefined
    }
    programmaticScroll = true
    scrollingToEnd = end !== undefined
    placedQuestionKey = null
    let previousY = window.scrollY
    let stableFrames = 0
    let frames = 0
    const settle = () => {
        stableFrames = window.scrollY === previousY ? stableFrames + 1 : 0
        previousY = window.scrollY
        if (stableFrames >= SCROLL_STABLE_FRAMES || ++frames >= SCROLL_MAX_FRAMES) {
            finishProgrammaticScroll()
            measureVisibility()
            if (followAtDestination) following.value = atTranscriptEnd.value
            if (deferredPrefetch) {
                deferredPrefetch = false
                prefetchOlder()
            }
        } else scrollFrame = requestAnimationFrame(settle)
    }
    const settleAfterMove = () => { scrollFrame = requestAnimationFrame(settle) }
    if (target === undefined || eink.value) {
        scroll()
        settleAfterMove()
    } else {
        const viewport = window.visualViewport
        const top = Math.max(readableTop.value, viewport?.offsetTop ?? 0)
        const bottom = Math.min(readableBottom(), viewport ? viewport.offsetTop + viewport.height : window.innerHeight)
        const reduced = reducedMotion?.matches ?? false
        const move = retarget ? readerMovement.retarget : readerMovement.move
        move(target, bottom - top, settings.readerSpeed, reduced, settleAfterMove)
    }
    measureVisibility()
}

function markScrollIntent(event: Event) {
    const target = event.target instanceof Element ? event.target : null
    if (target?.closest('[role="dialog"], [role="menu"]')) return
    // A card press can open a control or start a drag; unclaimed pans can scroll the page.
    if (target?.closest('[data-session-container-card]') && (event.defaultPrevented || ["pointerdown", "click"].includes(event.type))) return
    // Working in the bottom panel (focusing or typing in the note) is not reading:
    // the placed question keeps following the panel's height.
    if (target?.closest('.agent-composer') && ["pointerdown", "click", "keydown"].includes(event.type)) return
    // Real input interrupts a pending jump; every later momentum frame remains
    // a user scroll too, without needing another wheel/touch/key event.
    invalidateJump()
}
function markScrollKey(event: KeyboardEvent) {
    if (["ArrowUp", "ArrowDown", "PageUp", "PageDown", "Home", "End", " "].includes(event.key)) markScrollIntent(event)
}

// Rendered question HTML arrives asynchronously; only a change of the questions
// themselves invalidates the highlighted source block.
watch(() => answerSet.value && JSON.stringify(answerSet.value.questions.map(q =>
    [q.sourceId, q.number, q.title, q.body, q.recommendation, q.options.map(o => [o.letter, o.text])])), async () => {
    const placed = placedQuestionKey
    clearQuestionHighlight()
    placedQuestionKey = placed
    await nextTick()
    // A new-set or explicit jump may already have highlighted its destination.
    const index = composerEl.value?.visibleQuestion()
    if (!highlighted.length && index != null) void showQuestion(index, false)
}, {flush: 'post'})

watch([() => route.query.answers, answerSet, composerEl], async ([requested, questions, composer]) => {
    if (requested !== '1' || !questions || !composer) return
    await nextTick()
    void composer.openAnswers()
    const {answers: _answers, ...query} = route.query
    await router.replace({query, hash: route.hash})
}, {flush: 'post'})

watch(answerSet, () => {
    void nextTick(() => {
        measureComposer()
        pager.measure()
        measureVisibility()
    })
})
watch(shown, () => void nextTick(measureVisibility))
watch(eink, () => void nextTick(() => {
    measureComposer()
    pager.measure()
    measureVisibility()
}))

let layoutObserver: ResizeObserver | null = null
onMounted(() => {
    reducedMotion?.addEventListener?.('change', onReducedMotion)
    window.addEventListener("scroll", onScroll, {passive: true})
    window.addEventListener("wheel", markScrollIntent, {passive: true})
    window.addEventListener("touchmove", markScrollIntent, {passive: true})
    window.addEventListener("pointerdown", markScrollIntent, {passive: true})
    window.addEventListener("click", markScrollIntent, {capture: true})
    window.addEventListener("keydown", markScrollKey)
    window.addEventListener("keydown", jumpKey)
    window.addEventListener("resize", measureVisibility)
    window.addEventListener("resize", measureComposer)
    if (typeof ResizeObserver !== "undefined") {
        layoutObserver = new ResizeObserver(() => {
            measureComposer()
            pager.measure()
            measureVisibility()
            // A following reader keeps the end in view when the layout below it
            // grows (the fixed composer's answer steps can render during or after
            // the end jump); a jump to content in flight is left alone.
            if (positionReady && following.value && !atTranscriptEnd.value && (!programmaticScroll || scrollingToEnd)) scrollToEnd('follow')
        })
        layoutObserver.observe(document.body)
    }
})
onBeforeUnmount(() => {
    reducedMotion?.removeEventListener?.('change', onReducedMotion)
    window.removeEventListener("scroll", onScroll)
    window.removeEventListener("wheel", markScrollIntent)
    window.removeEventListener("touchmove", markScrollIntent)
    window.removeEventListener("pointerdown", markScrollIntent)
    window.removeEventListener("click", markScrollIntent, {capture: true})
    invalidateJump()
    window.removeEventListener("keydown", markScrollKey)
    window.removeEventListener("keydown", jumpKey)
    window.removeEventListener("resize", measureVisibility)
    window.removeEventListener("resize", measureComposer)
    layoutObserver?.disconnect()
})

function entryDomId(id: string): string {
    return `entry-${id}`
}

// ---- live follow ----------------------------------------------------------
let unfollow: (() => void) | null = null
let unmounted = false
// Measure each DOM update in order; an active follow movement can be retargeted.
let appendQueue = Promise.resolve()

/** Scroll to the transcript, not the blank space reserved for answer jumps. */
function scrollToEnd(mode: EndScroll) {
    answerJumpSpace.value = false
    const bottom = transcriptEl.value?.getBoundingClientRect().bottom
    const target = bottom === undefined ? undefined : Math.max(0, Math.ceil(bottom + window.scrollY - readableBottom()))
    scrollProgrammatically(() => {
        if (eink.value) pager.end()
        else if (target !== undefined) window.scrollTo(0, target)
    }, false, mode === 'instant' ? undefined : target, mode)
}

async function onLiveAppend(entries: RenderedEntry[]) {
    if (transcript.value === null || entries.length === 0) return
    // Read before the DOM grows: document padding is not
    // transcript content, so browser scrollHeight cannot determine follow mode.
    measureVisibility()
    const follow = autoFollow.value && following.value
    const calls = new Set([...transcript.value.entries, ...pending.value, ...entries]
        .filter((e) => e.kind === "tool_call").map((e) => e.call_id))
    const visible = visibleEntries(entries, calls)
    for (const entry of entries) if (entry.kind === 'queued' && entry.removed) unseenMessages.value.delete(entry.id)
    if (!follow) messageIds(visible).forEach(id => unseenMessages.value.add(id))
    if (eink.value && !follow && (pending.value.length > 0 || visible.length > 0 || entries.some(entry => entry.kind === 'queued'))) {
        pending.value.push(...entries)
        return
    }
    transcript.value.entries = mergeEntries(transcript.value.entries, entries)
    await nextTick()
    // Rendering can place a newly visible question and pause follow.
    // A reply jump that would expose the end has already armed follow. New
    // output supersedes its alignment, just as it would after an instant jump.
    if (follow && positionReady && following.value) scrollToEnd('follow')
    else {
        if (follow && !following.value) messageIds(visible).forEach(id => unseenMessages.value.add(id))
        measureVisibility()
    }
}

async function applyPending() {
    if (transcript.value === null || pending.value.length === 0) return
    transcript.value.entries = mergeEntries(transcript.value.entries, pending.value)
    pending.value = []
    await nextTick()
    pager.measure()
}

watch(autoFollow, async () => {
    const follow = autoFollow.value && atTranscriptEnd.value
    await applyPending()
    if (follow) scrollToEnd('instant')
    else measureVisibility()
})

/** How often a live session without a transcript tries to follow it again. */
const AWAITING_RETRY_MS = 2000
let awaitingRetry: ReturnType<typeof setTimeout> | null = null

function stopFollowing() {
    if (awaitingRetry !== null) clearTimeout(awaitingRetry)
    awaitingRetry = null
    unfollow?.()
    unfollow = null
}

function startFollowing(view: TranscriptView) {
    if (unmounted) return // left before the transcript arrived
    const activeTranscript = transcript.value
    unfollow = dashboard?.follow(
        {
            prefix: prefix.value,
            agent: agent.value,
            session_id: sessionId.value,
            subagent_id: agentId.value,
        },
        view.offset,
        settings.agentContext,
        {onAppend: (entries, availability, state, context, subagents, shells) => {
            if (transcript.value === activeTranscript && subagents !== undefined) sessionSubagents.value = subagents
            if (transcript.value === activeTranscript && shells !== undefined) sessionShells.value = shells
            if (transcript.value === activeTranscript && context !== undefined) sessionContext.value = context
            if (transcript.value === activeTranscript && transcript.value && state !== undefined) transcript.value.agent_state = state
            if (transcript.value === activeTranscript && transcript.value && availability) transcript.value.chat = availability
            if (transcript.value === activeTranscript) chat.observe(entries)
            appendQueue = appendQueue.then(async () => {
                if (!unmounted && transcript.value === activeTranscript) await onLiveAppend(entries)
            })
        },
        // A live session without a transcript is refused until its agent writes
        // one; follow it again from the start until then.
        onError: () => {
            if (!view.awaiting_transcript || unmounted || transcript.value !== activeTranscript) return
            awaitingRetry = setTimeout(() => {
                awaitingRetry = null
                if (!unmounted && transcript.value === activeTranscript) startFollowing(view)
            }, AWAITING_RETRY_MS)
        }},
    ) ?? null
}

onBeforeUnmount(() => {
    unmounted = true
    chat.reset({sessionChanged: true})
    stopFollowing()
})

function selectJump(target: string) {
    void jump(target as "start" | "latest" | "end" | `entry:${string}`)
}

const toolReveal = shallowRef<{entryId: string}>()

/** An activity row identifies a provider call, not a transcript entry. */
async function revealToolCall(callId: string): Promise<boolean> {
    if (unmounted || !transcript.value || loadedAnswerSession.value !== answerSessionKey.value) return false
    const call = (entry: RenderedEntry) => entry.kind === 'tool_call' && entry.call_id === callId
    const rendered = shown.value.find(call)
    const entry = rendered ?? pending.value.find(call)
    const root = transcriptEl.value
    if (!entry || !root) return false
    const findTarget = () => {
        const element = document.getElementById(entryDomId(entry.id))
        return root.contains(element) ? element : null
    }
    let target = findTarget()
    if (rendered && !target) return false

    // A buffered match is also a destination. Once accepted, a newer jump
    // can supersede this one without turning it into an unresolved call.
    const current = beginJump()
    following.value = false
    if (!rendered) {
        await applyPending()
        if (!current()) return true
        target = findTarget()
    }
    if (!target) return true
    const request = {entryId: entry.id}
    toolReveal.value = request
    await nextTick()
    if (toolReveal.value === request) toolReveal.value = undefined
    if (!current()) return true
    pager.measure()
    const destination = Math.max(0, target.getBoundingClientRect().top + window.scrollY - readableTop.value)
    scrollProgrammatically(() => eink.value ? pager.goToElement(target) : window.scrollTo(0, destination), false, destination)
    return true
}
defineExpose({revealToolCall})

const LATEST_ANSWER_MAX_PAGES = 5

async function jump(destination: "auto" | "latest" | "end" | "start" | `entry:${string}` = "auto") {
    if (unmounted || !transcript.value || loadedAnswerSession.value !== answerSessionKey.value) return false
    const current = beginJump()
    following.value = false
    if (destination === "auto" || destination === "latest" || destination === "end") {
        await applyPending()
        if (!current()) return false
        unseenMessages.value.clear()
    }
    if (destination === "start") {
        await loadOlder({all: true}, current)
        if (!current()) return false
        scrollProgrammatically(() => eink.value ? pager.goToElement(transcriptEl.value!) : window.scrollTo(0, 0), false, 0)
        return true
    }
    if (destination.startsWith("entry:")) {
        await loadOlder({until: destination.slice(6)}, current)
        if (!current()) return false
    }
    // The latest answer may lie before a long run of tool calls.
    // Bounded: a history whose last prompt has no reply must not be paged in whole.
    for (let pages = 0; pages < LATEST_ANSWER_MAX_PAGES && destination === "latest" && latestAnswer.value === null && olderStart.value > 0 && !olderFailed.value; pages++) {
        await loadOlder({}, current)
        if (!current()) return false
    }
    const target = destination === "latest" ? latestAnswer.value : destination.startsWith("entry:") ? destination.slice(6) : null
    const el = target === null ? null : document.getElementById(entryDomId(target))
    if (el) {
        // Explicit answer jumps may put a short reply under the header; ordinary
        // reading only reserves the composer's measured height.
        answerJumpSpace.value = true
        await nextTick()
        if (!current()) return false
        // A short answer's start already exposes the transcript end. Arm follow
        // from the destination geometry, never an intermediate animation frame.
        const destinationY = Math.max(0, el.getBoundingClientRect().top + window.scrollY - readableTop.value)
        const transcriptBottom = transcriptEl.value!.getBoundingClientRect().bottom + window.scrollY
        following.value = transcriptBottom - destinationY <= readableBottom() + 1
        scrollProgrammatically(() => {
            if (eink.value) pager.goToElement(el)
            else el.scrollIntoView({block: "start"})
        }, true, destinationY)
    } else {
        following.value = true
        scrollToEnd('jump')
    }
    return true
}

/** The REST path of this transcript, without the leading `/api/repos/`. */
const transcriptPath = computed(() =>
    [
        prefix.value,
        "sessions",
        agent.value,
        sessionId.value,
        ...(agentId.value === null ? [] : ["subagents", agentId.value]),
    ]
        .map(encodeURIComponent)
        .join("/"),
)

// ---- details left out of the list ---------------------------------------------
/** Withheld meta content, thinking text and tool inputs, fetched on first open. */
const details = useEntryDetails(() => transcriptPath.value)
const loadedContent = details.content
const contentFailed = details.failed

async function expandMeta(id: string, event: Event) {
    if (!(event.target as HTMLDetailsElement).open) return
    await details.load(id)
    await nextTick()
    pager.measure()
}

// Ordinary thinking still requires Show thinking. Compact changes only the
// disclosure default; opening a block loads its text as before.
const openThinking = ref<Record<string, boolean>>({})
function thinkingOpen(id: string): boolean {
    return openThinking.value[id] ?? !settings.compactTranscript
}
async function preserveDisclosurePosition(modeChange: boolean) {
    // Capture the current entry each time, including when a lazy body arrives.
    // A reader who scrolls away during the request gets a new anchor, not a jump back.
    const view = transcript.value
    const generation = jumpGeneration
    const anchor = positionReady && !following.value && !readerMovement.active() ? firstVisibleEntry() : null
    const top = anchor?.getBoundingClientRect().top ?? 0
    if (modeChange) openThinking.value = {}
    await nextTick()
    if (!positionReady || unmounted || transcript.value !== view || generation !== jumpGeneration) return
    pager.measure()
    if (following.value && modeChange) scrollToEnd('instant')
    else if (anchor?.isConnected) {
        const box = anchor.getBoundingClientRect()
        const offset = box.top - (top + box.height <= readableTop.value ? readableTop.value : top)
        if (Math.abs(offset) >= 1) {
            const y = window.scrollY + offset
            scrollProgrammatically(() => eink.value ? pager.goToPosition(y) : window.scrollTo(0, y))
        }
    }
    measureVisibility()
}
watch([() => settings.compactTranscript, loadedContent, contentFailed], ([compact], [previous]) => {
    void preserveDisclosurePosition(compact !== previous)
}, {deep: true})
async function showThinkingText(id: string) {
    await details.load(id)
    await nextTick()
    pager.measure()
}
async function toggleThinking(id: string, open: boolean, redacted: boolean) {
    openThinking.value[id] = open
    if (open && !redacted) await showThinkingText(id)
}
let thinkingObserver: IntersectionObserver | null = null
const thinkingTargets = new Map<string, Element>()
function watchThinking(el: unknown, id: string) {
    const target = el instanceof Element ? el : null
    const previous = thinkingTargets.get(id)
    if (previous === target) return
    if (previous) {
        thinkingObserver?.unobserve(previous)
        thinkingTargets.delete(id)
    }
    if (!target || id in loadedContent.value) return
    if (typeof IntersectionObserver === "undefined") { void showThinkingText(id); return }
    thinkingObserver ??= new IntersectionObserver(entries => {
        for (const entry of entries) {
            if (!entry.isIntersecting) continue
            const seen = [...thinkingTargets].find(([, element]) => element === entry.target)?.[0]
            if (seen === undefined) continue
            thinkingObserver?.unobserve(entry.target)
            thinkingTargets.delete(seen)
            void showThinkingText(seen)
        }
    }, {rootMargin: "50% 0px"})
    thinkingTargets.set(id, target)
    thinkingObserver.observe(target)
}
onBeforeUnmount(() => { thinkingObserver?.disconnect(); thinkingTargets.clear() })

// ---- older pages -----------------------------------------------------------------
let olderRequest: Promise<void> | null = null

/** The first entry at or below the header: what stays put while a page is prepended. */
function firstVisibleEntry(): Element | null {
    for (const el of Array.from(transcriptEl.value?.children ?? [])) {
        if (el.id.startsWith("entry-") && el.getBoundingClientRect().bottom > readableTop.value) return el
    }
    return null
}

/**
 * Prepend the page before the loaded entries: the default page, everything
 * (`all`), or back to the entry `until` names. Only a still-current jump
 * can skip preserving the reader's visible anchor after the prepend.
 */
async function loadOlder(request: {all?: boolean; until?: string} = {}, jumpCurrent?: () => boolean) {
    const view = transcript.value
    const session = answerSessionKey.value
    const mode = settings.agentContext
    const sameView = () => !unmounted && transcript.value === view && answerSessionKey.value === session && settings.agentContext === mode
    const needed = () => view && sameView() && (!jumpCurrent || jumpCurrent()) && olderStart.value > 0
        && (request.until === undefined || !view.entries.some(e => e.id === request.until))
    while (needed() && olderRequest) await olderRequest
    if (!view || !needed()) return
    const params = new URLSearchParams({meta: mode, before: String(olderStart.value)})
    if (request.all) params.set("limit", String(olderStart.value))
    if (request.until !== undefined) params.set("until", request.until)
    loadingOlder.value = true
    olderRequest = (async () => {
        try {
            const page = await apiFetch<TranscriptView>(`/api/repos/${transcriptPath.value}?${params}`)
            if (!sameView()) return
            const anchor = firstVisibleEntry()
            const beforeY = window.scrollY
            const anchorTop = anchor?.getBoundingClientRect().top ?? 0
            view.entries.unshift(...page.entries)
            olderStart.value = page.start ?? 0
            olderFailed.value = false
            await nextTick()
            if (!sameView()) return
            if (anchor && !jumpCurrent?.()) {
                const moved = anchor.getBoundingClientRect().top - anchorTop
                if (programmaticScroll) {
                    // The browser may have already anchored some or all of the scroll.
                    readerMovement.shiftBy(moved + window.scrollY - beforeY)
                    if (moved) window.scrollTo(0, window.scrollY + moved)
                } else if (moved) scrollProgrammatically(() => window.scrollTo(0, window.scrollY + moved))
            }
            pager.measure()
        } catch (e) {
            if (!sameView()) return
            if (e instanceof Unauthorized) await router.push({name: "login"})
            else olderFailed.value = true
        } finally {
            loadingOlder.value = false
            olderRequest = null
        }
    })()
    await olderRequest
}

async function load() {
    chat.reset()
    const sourceSession = answerSessionKey.value
    try {
        const mode = settings.agentContext
        const view = await apiFetch<TranscriptView>(
            `/api/repos/${transcriptPath.value}?meta=${mode}`,
        )
        if (unmounted || mode !== settings.agentContext || sourceSession !== answerSessionKey.value) return // superseded load
        invalidateJump()
        stopFollowing()
        details.reset()
        openThinking.value = {}
        // Blocks reused across the reload must be watched again for the new text.
        thinkingObserver?.disconnect()
        thinkingTargets.clear()
        olderStart.value = view.start ?? 0
        olderFailed.value = false
        sessionPrompts.value = view.prompts ?? []
        pending.value = []
        unseenMessages.value.clear()
        sessionContext.value = null
        sessionSubagents.value = undefined
        sessionShells.value = undefined
        transcript.value = view
        loadedAnswerSession.value = sourceSession
        const activeView = transcript.value
        const sameView = () => !unmounted && transcript.value === activeView && sourceSession === answerSessionKey.value && mode === settings.agentContext
        const generation = jumpGeneration
        const current = () => sameView() && jumpGeneration === generation
        startFollowing(view)
        await nextTick()
        if (!sameView()) return
        const bottomPanel = (composerEl.value?.$el as HTMLElement | undefined) ?? agentStrip.value
        if (bottomPanel) layoutObserver?.observe(bottomPanel)
        measureComposer()
        await nextTick()
        if (!sameView()) return
        pager.measure()
        measureVisibility()
        let placedQuestion = false
        if (!positionReady) {
            // Read the patched composer directly, rather than racing its visibility watcher.
            const visible = composerEl.value?.visibleQuestion()
            if (visible !== null && visible !== undefined) showNewAnswerSet(visible)
            const index = queuedQuestion
            queuedQuestion = null
            positionReady = true
            const hash = route.hash ? route.hash.slice(1) : null
            // A deep link into an older page loads back to it first.
            if (hash?.startsWith("entry-") && !document.getElementById(hash)) {
                await loadOlder({until: hash.slice("entry-".length)}, current)
            }
            if (!current()) return
            const target = hash ? document.getElementById(hash) : null
            if (target) {
                scrollProgrammatically(() => eink.value ? pager.goToElement(target) : target.scrollIntoView({block: "start"}))
            } else {
                placedQuestion = index !== null && await showQuestion(index, true, current)
                if (!current()) return
                if (!placedQuestion) scrollToEnd('instant')
            }
        }
        measureVisibility()
        following.value = !placedQuestion && atTranscriptEnd.value
        lastScrollY = window.scrollY
    } catch (e) {
        if (e instanceof Unauthorized) {
            await router.push({name: "login"})
        } else if (e instanceof Error && e.message.startsWith("API error 404")) {
            error.value = agentId.value === null ? "Session not found." : "Subagent not found."
        } else {
            error.value = "The session could not be loaded."
        }
    }
}

const summaryUrl = () => `/api/repos/${[prefix.value, "sessions", agent.value, sessionId.value].map(encodeURIComponent).join("/")}/summary`
let summaryRequest: AbortController | undefined
function loadSummary() {
    summaryRequest?.abort()
    const request = summaryRequest = new AbortController()
    sessionContainer.value = null
    summaryLoaded.value = false
    fileContainer.value = null
    parentTitle.value = "Parent session"
    updatedTitle.value = null
    if (![route.params.prefix, route.params.agent, route.params.sessionId].every(value => typeof value === "string" && value.length > 0)) return
    void apiFetch<SessionSummary>(summaryUrl(), {signal: request.signal}).then(parent => {
        if (request.signal.aborted) return
        parentTitle.value = parent.title
        sessionContainer.value = parent.container ?? null
    }).catch(() => {}).finally(() => {
        if (!request.signal.aborted) summaryLoaded.value = true
    })
}
watch([prefix, agent, sessionId], loadSummary, {flush: "sync"})
onBeforeUnmount(() => summaryRequest?.abort())
// A card title is a change signal, not necessarily newer than the transcript
// we just loaded. Read the canonical summary without reloading the reader.
watch(liveTitle, (label, _old, onCleanup) => {
    if (!label || label === (agentId.value === null ? title.value : updatedTitle.value?.title ?? parentTitle.value)) return
    const request = new AbortController()
    onCleanup(() => request.abort())
    void apiFetch<SessionSummary>(summaryUrl(), {signal: request.signal}).then(summary => {
        if (!request.signal.aborted) updatedTitle.value = summary
    }).catch(() => {})
})
onMounted(() => { void load(); loadSummary() })
watch(() => dashboard?.state.connected, (connected, previous) => {
    if (connected !== previous) chat.reset()
})
watch([prefix, agent, sessionId, agentId], () => {
    invalidateJump()
    following.value = false
    fileContainer.value = null
    attachments.value = []
    positionReady = false
    queuedQuestion = null
    answerJumpSpace.value = false
    chat.reset({sessionChanged: true})
    void load()
})
// Changing Agent context re-reads the transcript and resubscribes with the new mode.
watch(
    () => settings.agentContext,
    () => {
        // Stop the old-mode appends at once; `load` resubscribes with the new mode.
        stopFollowing()
        void load()
    },
)
</script>

<template>
    <div :class="{'answer-jump-space': answerJumpSpace}" :style="{'--session-readable-top': `${readableTop / rootZoom()}px`, '--composer-height': `${composerHeight / rootZoom()}px`, '--session-root-zoom': rootZoom(), '--reader-controls-bottom': `${readerControlsBottom / rootZoom()}px`}">
        <TitleBar @readable-top="readableTop = $event" @jump-to-end="jump('end')" :title="title" :fallback-title="fallbackTitle" :crumbs="crumbs" context="session" :container="sessionContainer" :card-constrained="cardConstrained" :session="transcript ? {agent: transcript.agent, profile: transcript.profile, models: transcript.models, id: transcript.session_id} : null" :follow-count="followCount">
            <span v-if="transcript" class="follow-indicator">
                <IconButton icon="page-down" :label="followLabel" :variant="!following || !atTranscriptEnd || followCount ? 'tonal' : 'text'" @click="jump('end')" />
                <span v-if="followCount" class="follow-count" aria-hidden="true">{{ followCount }}</span>
            </span>
        </TitleBar>
        <SessionContainerCard :container="sessionContainer" @constrained="cardConstrained = $event" />
        <div class="page">
            <p v-if="dashboard && !dashboard.state.connected" class="notice ui-notice">Connecting…</p>
            <p v-if="error" class="notice ui-notice">{{ error }}</p>
            <p v-else-if="transcript === null" class="muted">Loading…</p>
            <template v-else>
                <p v-if="transcript.entries.length === 0 && olderStart === 0" class="muted">{{ transcript.awaiting_transcript ? 'No messages yet.' : 'This session is empty.' }}</p>
                <div v-if="olderStart > 0" class="older-entries">
                    <Button class="load-older" variant="text" :disabled="loadingOlder" @click="void loadOlder()">
                        {{ loadingOlder ? "Loading earlier entries…" : olderFailed ? "Earlier entries could not be loaded. Retry" : "Show earlier entries" }}
                    </Button>
                </div>
                <article ref="transcriptEl" class="transcript" @click="openContainerFile($event); chooseTranscriptOption($event)">
                    <template v-for="{entry: e, stamp, divider, turnStart} in timeline" :key="e.id">
                        <div v-if="divider" class="date-divider">{{ divider }}</div>
                        <TranscriptHeader v-if="(stamp && e.kind === 'user' && !e.meta) || (turnStart && e.kind !== 'assistant')" :model="turnStart ? (('model' in e && e.model) || 'Agent') : undefined" :time="stamp?.time" :datetime="e.timestamp ?? undefined" :title="stamp?.full" />
                        <CompactionDivider v-if="e.kind === 'compaction'" :id="entryDomId(e.id)" :trigger="e.trigger" :pre-tokens="e.pre_tokens" :post-tokens="e.post_tokens" />
                        <TranscriptEntry v-else-if="e.kind === 'queued'" :id="entryDomId(e.id)" kind="queued">
                            <AnswerCard v-if="e.answers?.length" :answers="e.answers" />
                            <TranscriptAttachments v-if="e.html" :html="e.html" :text="e.text" />
                            <PastedText v-for="(block, index) in (e.pasted ?? [])" :key="index" :html="block" />
                        </TranscriptEntry>
                        <TranscriptEntry
                            v-else-if="e.kind === 'user'"
                            :id="entryDomId(e.id)"
                            kind="user"
                            :meta="e.meta"
                        >
                            <details
                                v-if="e.meta && e.expandable"
                                class="meta-record"
                                @toggle="expandMeta(e.id, $event)"
                            >
                                <summary>{{ e.label || 'Agent context' }}</summary>
                                <TranscriptHtml
                                    v-if="e.id in loadedContent"
                                    class="prose"
                                    :html="loadedContent[e.id]!"
                                />
                                <p v-else-if="contentFailed[e.id]" class="muted">
                                    The content could not be loaded.
                                </p>
                                <p v-else class="muted">Loading…</p>
                            </details>
                            <p v-else-if="e.meta && !e.html" class="meta-label">{{ e.label || 'Agent context' }}</p>
                            <template v-else>
                                <p v-if="e.meta && e.label" class="meta-label">{{ e.label }}</p>
                                <TranscriptHtml v-if="e.meta && e.html" class="prose" :html="e.html" />
                                <template v-else>
                                    <AnswerCard v-if="e.answers?.length" :answers="e.answers" />
                                    <TranscriptAttachments v-if="e.html" :html="e.html" :text="e.text" />
                                </template>
                                <template v-if="!e.meta">
                                    <PastedText v-for="(block, index) in (e.pasted ?? [])" :key="index" :html="block" />
                                </template>
                                <TranscriptImage v-if="e.image" :url="imageUrl(e.image)" :href="router.resolve(imageTarget(e.image)).href" @open="openImage($event, e.image!)" />
                            </template>
                        </TranscriptEntry>
                        <TranscriptEntry
                            v-else-if="e.kind === 'assistant'"
                            :id="entryDomId(e.id)"
                            kind="assistant"
                        >
                            <TranscriptHeader v-if="e.model || turnStart" :model="e.model" :agent="turnStart" :time="turnStart ? stamp?.time : undefined" :datetime="e.timestamp ?? undefined" :title="stamp?.full" />
                            <TranscriptMarkdown :html="e.html" :text="e.text" :container="sessionContainer || ''" />
                        </TranscriptEntry>
                        <TranscriptEntry
                            v-else-if="e.kind === 'thinking'"
                            :id="entryDomId(e.id)"
                            kind="thinking"
                        >
                            <Disclosure label="Thinking" :open="thinkingOpen(e.id)" @update:open="toggleThinking(e.id, $event, e.redacted)">
                                <template #body>
                                    <div v-if="e.redacted" class="thinking-body"><p class="muted">(redacted)</p></div>
                                    <div v-else :ref="el => watchThinking(el, e.id)" class="thinking-body">
                                        <TranscriptHtml v-if="e.id in loadedContent" class="prose" :html="loadedContent[e.id]!" />
                                        <p v-else-if="contentFailed[e.id]" class="muted">The thinking could not be loaded. <Button class="retry-thinking" variant="text" @click="void showThinkingText(e.id)">Retry</Button></p>
                                        <p v-else class="muted">Loading…</p>
                                    </div>
                                </template>
                            </Disclosure>
                        </TranscriptEntry>
                        <ToolCall
                            v-else-if="e.kind === 'tool_call'"
                            :id="entryDomId(e.id)"
                            :call="e"
                            :timestamp-title="stamp?.full"
                            :reveal="toolReveal?.entryId === e.id ? toolReveal : undefined"
                            :compact="settings.compactTranscript"
                            :result="byCall.results.get(e.call_id) ?? null"
                            :subagents="byCall.subagents.get(e.call_id) ?? []"
                            :session-ref="sessionRef"
                            :image-url="imageUrl"
                            :details="details"
                        />
                        <TranscriptEntry
                            v-else-if="e.kind === 'tool_result'"
                            :id="entryDomId(e.id)"
                            kind="orphan"
                        >
                            <TranscriptHtml class="prose" :html="e.html" />
                            <TranscriptImage v-for="image in e.images" :key="`${image.block}:${image.nested}`" :url="imageUrl(image)" alt="Tool result image" />
                        </TranscriptEntry>
                        <TranscriptEntry
                            v-else-if="e.kind === 'subagent'"
                            :id="entryDomId(e.id)"
                            kind="orphan"
                        >
                            <router-link
                                :to="{name: 'subagent', params: {...sessionRef, agentId: e.agent_id}}"
                            >
                                Subagent: {{ e.description || e.agent_id }}
                            </router-link>
                        </TranscriptEntry>
                    </template>
                </article>
                <AgentComposer v-if="agentId === null" v-model:draft="draft" v-model:attachments="attachments" :max-files="dashboard?.state.uploads?.max_files" :uploads-enabled="dashboard?.state.uploads?.enabled ?? false" :max-file-bytes="(dashboard?.state.uploads?.max_file_mib ?? 0) * 1048576" :max-request-bytes="(dashboard?.state.uploads?.max_request_mib ?? 0) * 1048576" ref="composerEl" class="agent-composer"
                    :available="chatAvailable" :has-notice="!!modelFeedback" :model-control="canSendModelControl" :checking="chatChecking" :set="chatDisabled ? null : answerSet" :answers="answerSequence?.answers" :open-question="openQuestion" :newer="newerAnswerMessage" :answer-key="answerSessionKey"
                    :reason="chatReason"
                    :sending="sending" :awaiting="awaiting" :error="sendError" :status="sendStatus" @send="sendFreeMessage" @build-answers="captureAnswers" @send-answers="sendAnswers" @handled="answerSets.markHandled" @update:answers="answerSets.updateAnswers" @update:open-question="answerSets.setOpen" @show="showQuestion" @choose="chooseQuestionOption" @answer-visible="showNewAnswerSet" @discard="answerSets.dismiss()">
                    <template #notice>
                        <div v-if="modelFeedback" class="ui-notice" role="status">{{ modelFeedback }}</div>
                        <Button v-if="modelDeferred && modelOutcome?.request_id" variant="text" :disabled="requestingModel || dashboard?.state.connected === false" @click="void cancelModelChange()">Cancel pending model change</Button>
                    </template>
                    <template #strip><ContextBar :agent="transcript.agent" :context="sessionContext" :cache="cache?.state" :cache-age="cache?.age" :agent-state="transcript.agent_state" :agent-age="agentStateAge" :subagents="sessionSubagents" :shells="sessionShells" :reveal-shell="revealToolCall" :subagent-route="{prefix, agent, sessionId}" :profile="transcript.profile" :model="modelOutcome?.last_confirmed_model ?? latestModel" :model-label-kind="modelOutcome?.last_confirmed_model ? 'last-confirmed' : 'transcript'" :quota="sessionQuota" :quota-key="answerSessionKey" :refresh-quota="refreshSessionQuota" :change-model="modelPickerEligible" @change-model="openModelPicker" /></template>
                </AgentComposer>
                <div v-else ref="agentStrip" class="agent-strip"><ContextBar :agent="transcript.agent" :context="sessionContext" :cache="cache?.state" :cache-age="cache?.age" :agent-state="transcript.agent_state" :agent-age="agentStateAge" :subagents="sessionSubagents" :shells="sessionShells" :reveal-shell="revealToolCall" :subagent-route="{prefix, agent, sessionId}" :profile="transcript.profile" :model="latestModel" :quota="sessionQuota" :quota-key="answerSessionKey" :refresh-quota="refreshSessionQuota" /></div>
            </template>
            <FileDrawer :container="fileContainer || sessionContainer || ''" :attachment-base="`${sessionApi}/attachments`" :image-url="viewerImageUrl" :session="{prefix, agent, session_id: sessionId}" />
            <ModelPicker v-model:open="modelPickerOpen" :choices="modelChoices" :loading="loadingModelChoices" :pending="modelDeferred" :last-confirmed="modelOutcome?.last_confirmed_model" @select="selectModelFromPicker" @close-auto-focus="restoreModelPickerFocus" />
            <ReaderShortcuts v-model:open="shortcutsOpen" @close-auto-focus="restoreShortcutsFocus" />
            <PageNav :pager="pager" />
        </div>
    </div>
</template>

<style src="../styles/transcript-timeline.css"></style>
<style scoped>
.transcript :deep([data-answer-option]) { cursor: pointer; }
.page {
    position: relative;
    width: min(100%, var(--reader-width, var(--md-layout-content-max)));
    margin-left: calc((var(--md-layout-full) - min(var(--md-layout-full), var(--reader-width, var(--md-layout-content-max)))) * var(--content-position, var(--md-layout-center)));
    margin-right: 0;
    padding: 0 var(--md-space-16);
}
.page::after {
    content: "";
    display: block;
    height: var(--composer-height);
}
[data-profile="eink"] .page.page {
    padding-bottom: 0;
}
.answer-jump-space .page::after {
    height: max(var(--composer-height), calc(100dvh / var(--session-root-zoom) - var(--session-readable-top)));
}
/* On short screens the quota strip's extended target can reach the title bar. */
.title-bar { z-index: var(--md-layer-reader-header); }
.agent-composer {
    position: fixed;
    left: 0;
    right: 0;
    bottom: 0;
    /* The panel is flush with the screen bottom, including the safe-area inset. */
    z-index: var(--md-layer-panel);
}
.agent-composer:not(.collapsed) {
    /* Scroll the input on short screens without clipping the strip's hit targets. */
    max-height: calc(100dvh / var(--session-root-zoom) - var(--session-readable-top));
    display: flex;
    flex-direction: column;
}
.agent-composer:not(.collapsed) :deep(.composer-strip) { flex-shrink: 0; }
.agent-composer:not(.collapsed) :deep(.composer-input) { overflow-y: auto; }
.agent-composer.collapsed { bottom: 0; }
/* A subagent view has no composer; the context strip stays as the bottom panel's thin edge. */
.agent-strip { position: fixed; left: 0; right: 0; bottom: 0; z-index: var(--md-layer-panel); background: var(--md-panel-bg); border-top: 1px solid var(--md-outline-variant); }
.muted {
    color: var(--md-on-surface-variant);
}
.entry, .tool-call[id] {
    scroll-margin-top: var(--session-readable-top, 0px);
}
.entry.user.meta .meta-label,
.entry.user.meta summary {
    margin: 0;
    font-weight: 600;
}
.entry.user.meta summary {
    cursor: pointer;
}
.model,
.label {
    font-family: var(--md-font-mono);
    font-size: var(--md-type-label-medium-size);
    color: var(--md-on-surface-variant);
    margin-bottom: var(--md-space-4);
}
.older-entries {
    display: flex;
    justify-content: center;
    margin: var(--md-space-8) 0;
}
.entry.orphan :deep(pre) {
    white-space: pre-wrap;
    font-size: var(--md-type-body-small-size);
}

/* Rendered Markdown: comfortable spacing. The page's content width (the
   Quick settings preset) is the only cap on its line length. */
.prose {
    line-height: 1.65;
    overflow-wrap: anywhere;
}
.prose :deep(> :first-child) {
    margin-top: 0;
}
.prose :deep(> :last-child) {
    margin-bottom: 0;
}
.prose :deep(p),
.prose :deep(ul),
.prose :deep(ol),
.prose :deep(table),
.prose :deep(blockquote) {
    margin: var(--md-space-12) 0;
}
.prose :deep(h1),
.prose :deep(h2),
.prose :deep(h3),
.prose :deep(h4) {
    line-height: 1.3;
    margin: var(--md-space-24) 0 var(--md-space-8);
}
/* One step below the scale's natural h1-h3 mapping: a transcript is a conversation. */
.prose :deep(h1) {
    font-size: var(--md-type-title-medium-size);
}
.prose :deep(h2) {
    font-size: var(--md-type-title-small-size);
}
.prose :deep(h3),
.prose :deep(h4) {
    font-size: var(--md-type-body-medium-size);
}
.prose :deep(a) {
    color: var(--md-primary);
}
.prose :deep(code) {
    font-size: var(--md-type-body-medium-size);
    padding: 0 var(--md-space-4);
    background: var(--md-surface-container-low);
    border-radius: var(--md-shape-small);
}
.prose :deep(pre) {
    margin: var(--md-space-12) 0;
    padding: var(--md-space-8) var(--md-space-16);
    background: var(--md-surface-container-low);
    border: 1px solid var(--md-outline-variant);
    border-radius: var(--md-shape-medium);
    overflow-x: auto;
    line-height: 1.45;
    font-family: var(--md-font-mono);
    font-size: var(--font-size-code);
}
.prose :deep(pre code) {
    padding: 0;
    background: none;
    font-size: inherit;
}
.entry.user.meta .prose :deep(pre) {
    white-space: pre-wrap;
    border: none;
    padding: 0;
    background: none;
    margin: 0;
}
.prose :deep(table) {
    display: block;
    overflow-x: auto;
    border-collapse: collapse;
}
.prose :deep(th),
.prose :deep(td) {
    padding: var(--md-space-4) var(--md-space-8);
    border: 1px solid var(--md-outline-variant);
    text-align: left;
}
.prose :deep(blockquote) {
    padding-left: var(--md-space-16);
    border-left: var(--md-space-4) solid var(--md-outline-variant);
    color: var(--md-on-surface-variant);
}
.follow-indicator { position: relative; flex: none; }
.follow-count {
    position: absolute; top: 0; right: 0; pointer-events: none;
    min-width: var(--md-space-16); text-align: center;
    border-radius: var(--md-shape-full); background: var(--md-primary);
    color: var(--md-on-primary); font-size: var(--md-type-label-small-size);
}
</style>
