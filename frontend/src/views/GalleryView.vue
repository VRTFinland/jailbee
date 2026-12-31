<script setup lang="ts">
// The design system gallery (#167, `/ui`): the visual reference every view is
// checked against. Each panel scopes one theme and one display profile, so the
// whole system is judged on one screen. Behind login; linked from no menu.
// Portalled overlays preserve the sample panel's theme and display profile.
import {provide, reactive, ref} from "vue"
import {useWholePixelGroups} from "./wholePixels"
import {CONTEXT_SAMPLES} from "../components/ui/context-samples"
import {SESSION_MENU_IO} from "../composables/useAgentSessionStart"
import AnswerPanel from "../components/ui/AnswerPanel.vue"
import ReaderShortcuts from "../components/ReaderShortcuts.vue"
import SessionChooserSample from "../components/SessionChooserSample.vue"
import SessionContainerCard from "../components/SessionContainerCard.vue"
import ModelPicker from "../components/ModelPicker.vue"
import ContainerFileReader from "../components/ContainerFileReader.vue"
import type {FileEntry} from "../fileTypes"

async function sampleFile(path: string): Promise<FileEntry> {
    const metadata = {path, size: 240, mtime: 1700000000}
    if (path.endsWith('.md')) return {...metadata, kind: 'markdown', text: '', lines: [], html: '<p><strong>Readable file</strong></p><p>Markdown and source share the reading width, including <code>inline code</code>.</p>'}
    return {...metadata, kind: 'text', text: '', lines: [
        '<span class="k">def</span> <span class="nf">describe_reader</span>():',
        '    <span class="k">return</span> <span class="s">"A long source line wraps with a hanging indent while its line number stays aligned with the first visual line. '+ 'unbroken'.repeat(12) + '"</span>',
        '<span class="c1"># Line numbers remain in a separate fixed-width column.</span>',
    ]}
}
import CommitReview, {type Commit, type FileChange} from "../components/CommitReview.vue"

const COMMIT_SAMPLE: Commit = {
    sha: 'a1b2c3d'.padEnd(40, '0'), subject: 'Keep review changes readable', message: 'Keep review changes readable\n\nShow the intent and the patch together.',
    author: 'Example author', time: '2026-12-03T10:00:00Z', repo: '/work/repo',
    range: 'a1b2c3d..e4f5a6b', commits: [{sha: 'e4f5a6b'.padEnd(40, '0'), subject: 'Keep review changes readable', author: 'Example author', time: '2026-12-03T10:00:00Z'}],
    files: [
        {path: 'src/review.py', status: 'M', added: 1, removed: 1, binary: false, diff_html: '<div class="highlight"><pre><span class="gu">@@ -1 +1 @@</span>\n<span class="gd">-old_value = False</span>\n<span class="gi">+new_value = True</span>\n</pre></div>'},
        {path: 'assets/diagram.png', status: 'A', added: null, removed: null, binary: true, diff_html: ''},
        {path: 'generated/long-file-name-for-responsive-review.txt', status: 'A', added: 40000, removed: 0, binary: false, deferred: true, diff_html: ''},
    ],
}
async function sampleDiff(file: FileChange): Promise<FileChange> {
    return {...file, deferred: false, diff_html: '<div class="highlight"><pre><span class="gi">+Loaded on demand</span>\n</pre></div>'}
}
import BreadcrumbPopup from "../components/BreadcrumbPopup.vue"
import GalleryDashboard from '../components/GalleryDashboard.vue'
import ContainerList from '../components/ContainerList.vue'
import {PROTOCOL_VERSION, type ViewSettings, type FrontPageView} from '../protocol'
import {CONTEXT_MENU_SECTIONS, containerMenuItems} from '../test-data/contextMenus'
import TitleBar from "../components/TitleBar.vue"
import FilePathHeader from "../components/ui/FilePathHeader.vue"
import AgentComposer from "../components/AgentComposer.vue"
import IncomingComposerSample from "../components/IncomingComposerSample.vue"
import Disclosure from "../components/ui/Disclosure.vue"
import ToolCall from "../components/ToolCall.vue"
import type {EntryDetails} from "../composables/useEntryDetails"
import TranscriptEntry from "../components/ui/TranscriptEntry.vue"
import TranscriptHeader from "../components/TranscriptHeader.vue"
import TranscriptMarkdown from "../components/TranscriptMarkdown.vue"
import CompactionDivider from "../components/ui/CompactionDivider.vue"
import PastedText from "../components/ui/PastedText.vue"
import TranscriptAttachments from "../components/ui/TranscriptAttachments.vue"
import TranscriptImage from "../components/ui/TranscriptImage.vue"
import Button from "../components/ui/Button.vue"
import SendControl from "../components/ui/SendControl.vue"
import Dialog from "../components/ui/Dialog.vue"
import Field from "../components/ui/Field.vue"
import SelectionBar from "../components/ui/SelectionBar.vue"
import ActionMenu from "../components/ui/ActionMenu.vue"
import CommandQuestion from "../components/ui/CommandQuestion.vue"
import QueueEntry from "../components/ui/QueueEntry.vue"
import ProgressGallery from "../components/ProgressGallery.vue"
import CommandOutput from "../components/ui/CommandOutput.vue"
import Menu from "../components/ui/Menu.vue"
import MenuRow from "../components/ui/MenuRow.vue"
import SessionTitle from "../components/ui/SessionTitle.vue"
import MenuRowList from "../components/MenuRowList.vue"
import Select from "../components/ui/Select.vue"
import Icon from "../components/ui/Icon.vue"
import IconButton from "../components/ui/IconButton.vue"
import MenuButton from "../components/ui/MenuButton.vue"
import QuotaRow from "../components/ui/QuotaRow.vue"
import CompactQuotaList from "../components/ui/CompactQuotaList.vue"
import type {QuotaRow as QuotaReading} from "../protocol"
import FilterChips from "../components/ui/FilterChips.vue"
import Spinner from "../components/ui/Spinner.vue"
import BusyPill from "../components/ui/BusyPill.vue"
import Skeleton from "../components/ui/Skeleton.vue"
import NotificationMark from "../components/ui/NotificationMark.vue"
import NotificationTime from "../components/ui/NotificationTime.vue"
import {NOT_CONNECTED} from "../dashboard"
import StaleNotice from "../components/ui/StaleNotice.vue"
import Toast from "../components/ui/Toast.vue"
import NotificationRowControls from "../components/NotificationRowControls.vue"
import NotificationArchive from "../components/NotificationArchive.vue"
import NotificationSettingsTable from "../components/NotificationSettingsTable.vue"
import {defaultNotificationSettings} from "../browserNotifications"
import ListRow from "../components/ui/ListRow.vue"
import ContainerCard from "../components/ui/ContainerCard.vue"
import ResourceSparkline from "../components/ui/ResourceSparkline.vue"
import CardTarget from "../components/ui/CardTarget.vue"
import ChangeCount from "../components/ui/ChangeCount.vue"
import ChildSummary from "../components/ui/ChildSummary.vue"
import CountBadge from "../components/ui/CountBadge.vue"
import Meter from "../components/ui/Meter.vue"
import MountLetter from "../components/ui/MountLetter.vue"
import PrBadge from "../components/ui/PrBadge.vue"
import ListCell from "../components/ui/ListCell.vue"
import AgentPill, {type AgentReading} from "../components/ui/AgentPill.vue"
import SessionPill from "../components/ui/SessionPill.vue"
import SessionPillPlaceholder from "../components/ui/SessionPillPlaceholder.vue"
import ContainerDetails from "../components/ui/ContainerDetails.vue"
import ContextMeter from "../components/ui/ContextMeter.vue"
import ContextBar from "../components/ui/ContextBar.vue"
import MetricPopover from "../components/ui/MetricPopover.vue"
import HostBar from "../components/ui/HostBar.vue"
import AnswerCard from "../components/ui/AnswerCard.vue"
import AgentTimeline from "../components/ui/AgentTimeline.vue"
import ScreenLockSettings from "../components/ScreenLockSettings.vue"
import LoadHistoryChart from "../components/ui/LoadHistoryChart.vue"
import LockedView from "./LockedView.vue"
import type {ContainerDetailsView, HostHistory, HostStatus} from "../protocol"
import {menuRows, type MenuEntry} from "../components/ui/menuTree"
import RepoCounts from "../components/ui/RepoCounts.vue"
import type {CardExceptions, CardLatestSession, ContainerRow, HistorySample, QuickAction} from "../protocol"
import StatusChip, {STATUS_NAMES} from "../components/ui/StatusChip.vue"
import OutboxKindChip from "../components/ui/OutboxKindChip.vue"
import OutboxGallery from "../components/OutboxGallery.vue"
import TabStrip from "../components/ui/TabStrip.vue"
const sampleTab = ref('pending')
const detailSamples = reactive<Record<string, boolean>>({})
const childSamples = reactive<Record<string, boolean>>({})
const modelPickerSamples = reactive<Record<string, boolean>>({})
const sampleModels = [
    {tier: 'opus', model: 'jb.example.capable', label: 'example-capable'},
    {tier: 'sonnet', model: 'jb.example.standard', label: 'example-standard'},
]
let modelPickerOrigin: HTMLElement | null = null
function showModelSample(key: string, origin: HTMLElement) {
    modelPickerOrigin = origin
    modelPickerSamples[key] = true
}
function restoreModelSampleFocus(event: Event) {
    event.preventDefault()
    modelPickerOrigin?.focus({preventScroll: true})
}
import Switch from "../components/ui/Switch.vue"
import {rowStatuses} from "../components/ui/status"
import {ICON_NAMES} from "../components/ui/material-symbols/paths"
import iconLicence from "../components/ui/material-symbols/LICENSE?url&no-inline"
import iconNotice from "../components/ui/material-symbols/NOTICE.md?url&no-inline"
const sampleEdit = {
    kind: 'tool_call', id: 'sample-edit', call_id: 'sample-edit', name: 'Edit',
    summary: '✎ src/reader.ts +1 −1', timestamp: null, model: null,
} as const
const sampleEditDetails: EntryDetails = {
    content: ref({[sampleEdit.id]: `<pre class="tool-diff"><span class="ui-output-heading">src/reader.ts</span>\n<span class="ui-output-hunk">@@ -1,12 +1,12 @@</span>\n<span class="ui-output-removed">-const visible = false</span>\n<span class="ui-output-added">+const visible = true</span>\n${Array.from({length: 10}, (_, i) => `<span> context line ${i + 1}</span>`).join('\n')}</pre>`}),
    failed: ref({}),
    async load() {},
    reset() {},
}
const sampleAttachment = new File(['example'], 'notes.txt')
const sampleImage = new File([Uint8Array.from(atob('iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+a6r8AAAAASUVORK5CYII='), c => c.charCodeAt(0))], 'photo.png', {type: 'image/png'})
const progressQuestions = {questions: [
    {number: '3', title: 'Card minimum width', body: 'Which minimum width?', options: [{letter: 'a', text: '300 px'}, {letter: 'b', text: '340 px'}, {letter: 'c', text: '380 px'}], recommendation: 'a', start: 0, end: 1},
    {number: '3.1', title: 'Side panel height', body: 'How tall?', options: [{letter: 'a', text: 'Content height'}, {letter: 'b', text: 'A fixed share of the window, scrolling inside'}], recommendation: null, start: 0, end: 1},
    {number: '4', title: 'Anything else', body: 'Add detail.', options: [], recommendation: null, start: 0, end: 1},
]}
const sampleQuestions = {questions: [{number: '1', title: "Choose an approach", body: "Which approach should we take?", options: [{letter: "a", text: "Keep the current approach"}, {letter: "b", text: "Try a new approach"}], recommendation: "a", start: 0, end: 1}]}
const mergedQuestions = {questions: [
    {...sampleQuestions.questions[0]!, sourceId: 'message-1', sourceIndex: 0, older: true},
    {number: '12', title: 'Owner', body: 'Who should own this?', options: [], recommendation: null, start: 0, end: 1, sourceId: 'message-2', sourceIndex: 0, older: false},
]}
const THEMES = [
    {id: "light", label: "Light"},
    {id: "dark", label: "Dark"},
    {id: "eink", label: "E-ink"},
] as const
// JailBee is the only palette; the panel name keeps it so the panels read the same.
const PALETTES = [{id: "jailbee", label: "JailBee"}] as const
const PROFILES = [
    {id: "normal", label: "normal"},
    {id: "eink", label: "e-ink"},
] as const

const COLOUR_GROUPS: {title: string; roles: string[]}[] = [
    {
        title: "Surfaces",
        roles: [
            "surface", "surface-container-lowest", "surface-container-low", "surface-container",
            "surface-container-high", "surface-container-highest", "on-surface", "on-surface-variant",
            "outline", "outline-variant", "hairline", "panel-bg",
        ],
    },
    {title: "Primary", roles: ["primary", "on-primary", "primary-container", "on-primary-container"]},
    {title: "Indicators", roles: ["load-ok", "load-mid", "load-hi", "git-ahead", "git-behind", "pr", "network"].map(role => `indicator-${role}`)},
    {title: "Error", roles: ["error", "on-error", "error-container", "on-error-container"]},
    {
        title: "Phases",
        roles: ["booting", "autostart", "job", "failed"].flatMap((p) => [
            `phase-${p}`, `phase-${p}-container`, `on-phase-${p}-container`,
        ]),
    },
]

const TYPE_ROLES = ["title", "body", "label"].flatMap((role) =>
    ["large", "medium", "small"].map((size) => ({
        token: `${role}-${size}`,
        label: `${role[0].toUpperCase()}${role.slice(1)} ${size}`,
    })),
)

const BUTTON_VARIANTS = ["primary", "tonal", "text", "danger", "error"] as const
const notificationFilter = ref<"all" | "running" | "questions" | "failed">("all")
const archiveOpen = reactive<Record<string, boolean>>(Object.fromEntries(
    PALETTES.flatMap(a => THEMES.flatMap(t => PROFILES.map(p => [`${a.id}-${t.id}-${p.id}`, true]))),
))

/** The one live sample switch of each panel, keyed by panel. */
const followLive = reactive<Record<string, boolean>>(Object.fromEntries(
    PALETTES.flatMap((a) => THEMES.flatMap((t) => PROFILES.map((p) => [`${a.id}-${t.id}-${p.id}`, false]))),
))

const selectedTheme = reactive<Record<string, string>>(Object.fromEntries(
    PALETTES.flatMap((a) => THEMES.flatMap((t) => PROFILES.map((p) => [`${a.id}-${t.id}-${p.id}`, "light"]))),
))

/** The linked sample rows' chips, through the same mapping the views use. */
const ORCHESTRATOR_CHIPS = rowStatuses({state: "Running", phase: null, agent: "busy"})
const CHILD_CHIPS = rowStatuses({state: "Running", phase: "job", agent: "waiting"})

const EXCEPTIONS_SAMPLE: CardExceptions = {loose: true, loose_seconds_left: 7980, egress: ["pypi.org", "registry.npmjs.org", "crates.io"], mounts: [
    {kind: "docs", letter: "D", attached: true, configured: true, seconds_left: 2520, level: "hour", mode: "ro"},
    {kind: "claude-config", letter: "C", attached: false, configured: true, seconds_left: null, level: "off"},
    {kind: "npm", letter: "N", attached: true, configured: true, seconds_left: 300, level: "short"},
    {kind: "kube", letter: "K", attached: true, configured: true, seconds_left: 7200, level: "hours"},
    {kind: "gh", letter: "G", attached: true, configured: true, seconds_left: 18000, level: "long"},
    {kind: "ssh-agent", letter: "S", attached: true, configured: false, seconds_left: null, level: "unbounded"},
]}
const METRIC_HISTORY: HistorySample[] = [10, 25, 18, 40, 55, 42].map((cpu, index) => ({at: `2026-11-27T12:00:${String(index * 10).padStart(2, '0')}Z`, cpu_percent: cpu, memory_bytes: (200 + index * 20) * 1048576}))
const CARD_SAMPLES: ContainerRow[] = ["waiting", "busy", "idle", "shell", "error:quota", null].map(agent => ({
    name: `sample-${agent ?? 'stopped'}`, short_name: agent ?? 'stopped', agent, state: agent ? "Running" : "Stopped", phase: null,
    cells: [agent ?? "stopped"], depth: 0,
    // The busy sample is an orchestrator and the idle one a child of an unlisted orchestrator, for their title icons.
    orchestrator: agent === "busy", child_count: 0, child: agent === "idle" ? {orchestrator: null, orchestrator_short_name: "orch", state: "working", runner: null} : null,
    card: {history: agent ? [0, 20, 40, 60, 80].map((second, i) => ({at: new Date(Date.UTC(2026, 10, 27, 12, 0, second)).toISOString(), agent_state: ["busy", "waiting", null, "error", "idle"][i], cpu_percent: [10, 30, null, 50, 42][i], memory_bytes: [536870912, 805306368, null, 1073741824, 1073741824][i]})) : [],
        fresh_tokens: agent ? 1200000 : null, cache_read_tokens: agent ? 350000 : null,
        context: agent ? CONTEXT_SAMPLES.warning : null,
        sessions: agent ? [{agent: "agent", state: agent, activity_age_seconds: 20, state_age_seconds: 120, session_id: `s-${agent}`, identity: "unique", title: "Review the sign-in flow", model: "claude-opus-5-5", route: {source: "native", route: null, profile: null, builtin: false}, context: CONTEXT_SAMPLES.warning}] : [],
        cpu: {percent: agent === "busy" ? 90 : 42, limit_cores: null, load_level: agent === "busy" ? "hi" : "ok"},
        memory: {used_bytes: 1073741824, limit_bytes: null, load_level: "mid"}, git: {ahead: 1, behind: null, target: agent === "waiting" ? "orchestrator" : "host", fallback: agent === "waiting", diff: "+12 -3", ref_label: agent === "waiting" ? "vs host branch main (orchestrator orch not running or not seen yet)" : "vs host branch main"}, pr: agent === "waiting" ? {number: 42, state: "draft"} : null, inbox_unread: agent === "waiting" ? 3 : 0, outbox_pending: 0, warnings: agent === "waiting" ? [{kind: "conflict", label: "Merge conflict predicted"}, {kind: "failed_job", label: "Failed job"}] : [], network: agent === "waiting" ? "loose" : "strict",
        // The waiting sample deviates from its baseline in every way: the exception row with each mount level.
        exceptions: agent === "waiting" ? EXCEPTIONS_SAMPLE : {loose: false, loose_seconds_left: null, mounts: [], egress: []}},
}))

// Several sessions on one card, listed out of order (the card sorts them), under a name too long for the title row.
CARD_SAMPLES.push({...CARD_SAMPLES[0], name: "sample-sessions", agent: "waiting", orchestrator: false, child: null,
    cells: ["experiment-very-long-container-name-that-does-not-fit-anywhere"],
    card: {...CARD_SAMPLES[0].card!, pr: null, inbox_unread: 0, warnings: [], network: "strict", sessions: [
        {agent: "claude", state: "idle", activity_age_seconds: 5400, state_age_seconds: 5400, session_id: "m1", identity: "unique", title: "Rebuild fixtures"},
        {agent: "codex", state: "busy", activity_age_seconds: 3, state_age_seconds: 31, session_id: "m2", identity: "unique", title: "Check the mobile layout", model: "jb.codex.capable", route: {source: "current_mapping", route: "sol-high", profile: "codex", builtin: true}},
        {agent: "claude", state: "idle", activity_age_seconds: 240, state_age_seconds: 240, recent_idle: true, session_id: "m3", identity: "ambiguous", title: "Update the release notes"},
        {agent: "claude", state: "waiting", activity_age_seconds: 360, state_age_seconds: 360, session_id: "m4", identity: "unique", title: "Fix flaky tests"},
    ]}})

const NO_EXCEPTIONS: CardExceptions = {loose: false, loose_seconds_left: null, mounts: [], egress: []}
const AGENT_READINGS: AgentReading[] = [
    {state: "error:quota", age: 43, model: "Opus"}, {state: "waiting", age: 840, model: "Sonnet"}, {state: "busy", age: 480, model: "sol-h"},
    {state: "shell", age: 65, model: "terra-m"}, {state: "idle", age: 240, recentIdle: true, model: "astra"},
    {state: "idle", age: 93600, model: "review-gateway-medium"}, {state: "mystery", age: null, model: "?"},
]

// Ended, with a title too long for a whole footer.
const LATEST_SESSION: CardLatestSession = {prefix: 'sample', agent: 'claude', session_id: 'latest', title: 'Restore the checkout validation and move its tests to the shared builders',
    title_is_fallback: false, title_is_generic: false, live: false, activity_age_seconds: 5400}

const FIXED_CARD_SAMPLES: ContainerRow[] = [
    // Everything at once: nine mounts, two of the hidden ones attached, and a full footer.
    {...CARD_SAMPLES[0]!, name: 'fixed-access', short_name: 'feature-access-and-session-history-with-a-long-suffix',
        orchestrator: true, child_count: 64, active_child_count: 64, waiting_child_count: 2, error_child_count: 1, child_states: {working: 61, waiting: 2, error: 1},
        job: {label: 'failed', failed: true, kind: 'autostart', phase: 'services', error: 'Port 8080 is already in use'},
        card: {...CARD_SAMPLES[0]!.card!, inbox_unread: 128, outbox_pending: 120, pr: {number: 28491, state: 'draft', slug: 'example/widgets'}, context_session: 0,
            exceptions: {...EXCEPTIONS_SAMPLE, mounts: [...EXCEPTIONS_SAMPLE.mounts, ...['pip', 'terraform', 'vault'].map(kind => ({kind, letter: kind[0]!.toUpperCase(), attached: false, configured: true, seconds_left: null, level: 'off' as const}))]},
            cpu: {percent: 135, limit_cores: 2, load_level: 'mid'}, memory: {used_bytes: 7.6 * 1073741824, limit_bytes: 8 * 1073741824, load_level: 'hi'},
            git: {target: 'orchestrator', fallback: true, ahead: 35, behind: 6, diff: '+124780 -8427', wt: '+1200 -999', ref_label: 'vs host branch main (orchestrator orch not running or not seen yet)'},
            sessions: [{...CARD_SAMPLES[0]!.card!.sessions[0]!, agent: 'claude', session_id: 'access', identity: 'unique', cache_state: 'cooling', cache_age_seconds: 1500}]}},
    {...CARD_SAMPLES[6]!, name: 'fixed-busy', short_name: 'history-ingestion', phase: 'job', create_phase: 'cloning',
        card: {...CARD_SAMPLES[6]!.card!, exceptions: NO_EXCEPTIONS, git: {target: 'host', ahead: 0, behind: 0, diff: 'clean', wt: 'clean'},
            latest_session: {...LATEST_SESSION, live: true, title: 'Import the history'},
            cpu: {percent: 0, limit_cores: 2, load_level: 'ok'}, memory: {used_bytes: null, limit_bytes: null, load_level: 'ok'}}},
    {...CARD_SAMPLES[1]!, name: 'fixed-conflict', short_name: 'rebase-in-progress', orchestrator: false,
        card: {...CARD_SAMPLES[1]!.card!, context: CONTEXT_SAMPLES.pressure, network: 'loose', exceptions: {...NO_EXCEPTIONS, loose: true, egress: ['pypi.org'], mounts: EXCEPTIONS_SAMPLE.mounts.slice(0, 4)}, pr: {number: 42, state: 'merged', slug: 'example/widgets'},
            git: {target: 'pr', ahead: 3, behind: 1, diff: '+120 -4', wt: '+9 -2', ref_label: 'vs PR #42 head'}, warnings: [{kind: 'unresolved', label: 'Unresolved conflicts'}, {kind: 'conflict', label: 'Merge conflict predicted'}]}},
    // Nothing could be read, and nothing applies.
    {...CARD_SAMPLES[2]!, name: 'fixed-unknown', short_name: 'unknown', child: null,
        card: {...CARD_SAMPLES[2]!.card!, sessions: [], sessions_known: false, conflicts_known: false, context: null, network: null, exceptions: {...NO_EXCEPTIONS, mounts_known: false, egress_known: false}, git: {ahead: null, behind: null, diff: null, wt: null},
            cpu: {percent: null, limit_cores: 2, load_level: 'ok'}, memory: {used_bytes: null, limit_bytes: null, load_level: 'ok'}, inbox_unread: null, outbox_pending: null}},
    {...CARD_SAMPLES[5]!, name: 'fixed-none', short_name: 'host-checkout',
        card: {...CARD_SAMPLES[5]!.card!, exceptions: {...NO_EXCEPTIONS, mounts_access: 'configured'}, git: {applicable: false, ahead: null, behind: null, diff: null, wt: null}, latest_session: LATEST_SESSION}},
    {...CARD_SAMPLES[2]!, name: 'fixed-child', short_name: 'child', card: undefined},
]
const FIXED_CARD_ACTIONS = Object.fromEntries(FIXED_CARD_SAMPLES.map(({name}) => [name, ([
    ['mounts', 'Mounts', 'mounts'], ['egress', 'Egress', 'egress'], ['outbox', 'Outbox', 'outbox'], ['net-strict', 'Strict network'], ['net-loose-15m', 'Loose for 15 min'],
    ['diff-target', 'Diff with target'], ['diff-wt', 'Uncommitted changes'], ['git-pull', 'Pull from host'], ['job-log', 'Job output'],
] as const).map(([quick, label, view]): QuickAction => ({id: `${name}-${quick}`, label, section: '', danger: false, quick, view, target: name}))]))
const METERS: InstanceType<typeof Meter>['$props'][] = [
    {icon: 'cpu', share: 0.3}, {icon: 'memory', share: 0.75, level: 'warn'}, {icon: 'memory', share: 0.95, level: 'crit'}, {icon: 'cpu', share: null},
    {icon: 'data-usage', mark: '⧗', share: 0.62}, {icon: 'data-usage', mark: '❆', share: 0.05},
]
const PR_STATES = ['open', 'draft', 'merged', 'closed', null] as const

const LIST_CELL_SAMPLE: ContainerRow = {
    ...CARD_SAMPLES[0], child_count: 2, active_child_count: 1, child_states: {working: 1, done: 1},
    card: {...CARD_SAMPLES[0].card!, memory: {used_bytes: 1073741824, limit_bytes: 2147483648, load_level: 'ok'},
        context: CONTEXT_SAMPLES.pressure,
        sessions: [{agent: 'claude', state: 'busy', activity_age_seconds: 31, model: 'claude-opus-5-5', cache_state: 'warm'},
            {agent: 'codex', state: 'waiting', activity_age_seconds: 60, cache_state: 'cold'},
            {agent: 'claude', state: 'idle', activity_age_seconds: 120},
            {agent: 'claude', state: 'error:quota', activity_age_seconds: 120}],
        pr: {number: 42, state: 'draft', slug: 'example/widgets'}},
}
const LIST_CELLS = [
    ['cpu', '42%'], ['mem_pct', '50%'], ['agent_compact', 'waiting'], ['doing', 'pytest x2'],
    ['wt', '+12 -3'], ['sync', ''], ['conflict', 'conflict'], ['pr', '#42'], ['outbox', '✉3'],
    ['children', '1/2'], ['inbox', '3'], ['network', ''], ['loose_until', ''], ['mounts', ''], ['state', 'Running'], ['age', '3d'], ['context', '90% Pressure'],
]
/** The other context readings as the server words them; LIST_CELLS holds Pressure. */
const LIST_CONTEXTS = [['normal', '62%'], ['warning', '71% Warn'], ['optimize', '30% Optimize']] as const

const BREADCRUMB_CONTAINER: ContainerRow = {...CARD_SAMPLES[0]!, name: "sample-reader", new_session: {effective: 'claude', agents: ['claude-jb'], resumable: []}, short_name: "dev-plan-2", cells: ["dev-plan-2"], card: {...CARD_SAMPLES[0]!.card!, sessions: [
    {agent: "claude", state: "busy", activity_age_seconds: 180, session_id: "current", title: "UI grilling"},
    {agent: "claude", state: "idle", activity_age_seconds: 7200, session_id: "earlier", title: "Spec batch A"},
]}}
provide(SESSION_MENU_IO, {
    start() {},
})
const BREADCRUMB_ORCHESTRATOR: ContainerRow = {...CARD_SAMPLES[1]!, name: 'sample-orchestrator', short_name: 'orchestrator', orchestrator: true, child: null, child_count: 2}
const BREADCRUMB_CHILD: ContainerRow = {...CARD_SAMPLES[2]!, name: 'sample-child', short_name: 'child', child: {orchestrator: BREADCRUMB_ORCHESTRATOR.name, orchestrator_short_name: BREADCRUMB_ORCHESTRATOR.short_name, state: 'working', runner: null}}
const BREADCRUMB_STOPPED_CHILD: ContainerRow = {...CARD_SAMPLES[5]!, name: 'sample-stopped', child: {...BREADCRUMB_CHILD.child!, state: 'done'}}
const BREADCRUMB_REPO = {prefix: "sample", containers: [BREADCRUMB_CONTAINER, CARD_SAMPLES[1]!, CARD_SAMPLES[5]!]}
const BREADCRUMB_FAMILY_REPO = {prefix: BREADCRUMB_REPO.prefix, containers: [BREADCRUMB_CONTAINER, BREADCRUMB_ORCHESTRATOR, BREADCRUMB_CHILD, BREADCRUMB_STOPPED_CHILD]}
const BREADCRUMB_REPOS = [BREADCRUMB_REPO, {prefix: 'documentation', containers: []}]
const BREADCRUMB_FAMILY_REPOS = [BREADCRUMB_FAMILY_REPO]
const BREADCRUMB_SESSION_REPOS = [...BREADCRUMB_REPOS, {prefix: 'playground', containers: [{
    ...BREADCRUMB_CHILD, name: 'playground-ui', short_name: 'ui', card: {...BREADCRUMB_CHILD.card!, sessions: [
        {agent: 'claude', state: 'waiting', activity_age_seconds: 30, session_id: 'waiting', title: 'Review the menu navigation and focus restoration on touchscreens'},
        {agent: 'claude', state: 'busy', activity_age_seconds: 90, session_id: 'working', title: 'Check the release notes'},
    ]},
}]}]
const BREADCRUMB_MENUS = {
    global: [{id: 'settings', label: 'Settings', section: '', danger: false, context: 'global' as const, view: 'settings' as const}],
    repository: [{id: 'history', label: 'Session history', section: '', danger: false, context: 'repository' as const, view: 'session-history' as const, target: 'repo:sample'}],
    container: [{id: 'sessions', label: 'Sessions', section: '', danger: false, context: 'container' as const, view: 'sessions' as const}],
    session: [{id: 'more', label: 'Recent sessions', section: '', danger: false, context: 'session' as const, view: 'more-sessions' as const}],
}
const TABLE_COLUMNS = [{name: 'name', header: 'NAME'}, {name: 'state', header: 'ST'}, {name: 'cpu', header: 'CPU'}, {name: 'mem_pct', header: 'MEM'}]
const TABLE_SORTABLE = new Set(TABLE_COLUMNS.map(column => column.name))
const TABLE_EMPTY = new Set<string>()
const TABLE_REPOS = [{prefix: 'sample', containers: [
    {...LIST_CELL_SAMPLE, cells: ['reader', '', '42%', '50%']},
    {...CARD_SAMPLES[5]!, cells: ['stopped', '', '', '']},
]}]
const GALLERY_VIEW_SETTINGS: ViewSettings = {type: 'view_settings', v: PROTOCOL_VERSION, columns: TABLE_COLUMNS.map(column => column.name), sort_field: null, sort_desc: false,
    fields: [...TABLE_COLUMNS, {name: 'mounts', header: 'MOUNT'}, {name: 'network', header: 'LOOSE'}].map(({name, header}) => ({name, label: header, sortable: TABLE_SORTABLE.has(name), sort_desc_first: false, resource_display: ['cpu', 'mem_pct'].includes(name)}))}
const GALLERY_MENUS = Object.fromEntries([...BREADCRUMB_FAMILY_REPO.containers, ...BREADCRUMB_REPO.containers].map(row => [row.name, containerMenuItems(row.name, 'sample', [
    {id: 'files', label: 'Files', section: 'Quick', danger: false, view: 'files', icon: 'files', short_title: 'Files'},
    {id: 'sessions', label: 'Sessions', section: 'Quick', danger: false, view: 'sessions', icon: 'sessions', short_title: 'Sessions'},
    {id: 'outbox', label: 'Outbox', section: 'Quick', danger: false, view: 'outbox', icon: 'outbox', short_title: 'Outbox'},
    {label: 'Network', icon: 'network', items: [{id: 'egress', label: 'Egress…', section: '', danger: false, view: 'egress'}]},
])]))
const DETAILS_SAMPLE: ContainerDetailsView = {
    name: 'sample-waiting', mode: 'clone', base_image: 'Ubuntu 24.04', uptime_seconds: 7200,
    card: {...CARD_SAMPLES[0].card!, cpu: {percent: 380, limit_cores: 4, load_level: 'hi'},
        memory: {used_bytes: 1073741824, limit_bytes: 2147483648, load_level: 'mid'},
        sessions: [{agent: 'agent', state: 'waiting', activity_age_seconds: 120, latest_task: 'Review the migration', context: CONTEXT_SAMPLES.warning},
            {agent: 'agent', state: 'busy', activity_age_seconds: 10, latest_task: 'Run targeted tests', context: CONTEXT_SAMPLES.optimize},
            {agent: 'other', state: 'idle', activity_age_seconds: 300, latest_task: null}]},
    history: [0, 20, 40, 60, 80].map((second, i) => ({at: new Date(Date.UTC(2026, 10, 27, 12, 0, second)).toISOString(), agent_state: ["busy", "waiting", null, "error", "idle"][i], fresh_tokens: [100000, 120000, null, 150000, 180000][i], fresh_token_delta: [null, 20000, null, null, 30000][i], cpu_percent: [80, 160, null, 320, 380][i], memory_bytes: [536870912, 805306368, null, 1073741824, 1073741824][i]})),
}
const HOST_SAMPLE: HostStatus = {segments: [
    {kind: 'mem', label: 'Mem', text: '14.0G/16.0G', short: '88%', fraction: 0.875, level: 'warn'},
    {kind: 'swap', label: 'Swap', text: '1.0G/4.0G', short: '25%', fraction: 0.25, level: 'ok'},
    {kind: 'load', label: 'Load', text: '9.20 / 8', short: '9.20', fraction: null, level: 'crit'},
    {kind: 'pool', label: 'Pool', pool: 'default', text: '45.0G/100.0G', short: '45%', fraction: 0.45, level: 'ok'},
    {kind: 'root', label: '/', text: '195.0G/200.0G', short: '98%', fraction: 0.975, level: 'crit'},
]}
// Twelve hours of 30 s load samples on an 8-CPU host, ending at 14:05 UTC: a quiet
// morning, an hour with no samples (the service was down) and a climb past the
// CPU count to the bar's 9.20. The gallery has no dashboard, so HostBar gets it as its history source.
const HOST_HISTORY_END = Date.UTC(2026, 11, 1, 14, 5)
const HOST_HISTORY_SAMPLES = Array.from({length: 1440}, (_, i) => i)
    .filter(i => i < 600 || i >= 720)
    .map(i => ({at: new Date(HOST_HISTORY_END - (1439 - i) * 30_000).toISOString(),
        value: Number(Math.max(0.2, 2.6 + 1.8 * Math.sin(i / 110) + 0.6 * Math.sin(i / 13) + (i > 1300 ? (i - 1300) / 139 * 6.6 : 0)).toFixed(2))}))
HOST_HISTORY_SAMPLES[HOST_HISTORY_SAMPLES.length - 1]!.value = 9.2
// Shortly after install: one lone sample three hours back (a dot), a gap, then
// the last hour and a half. The CPUs line starts at the first sample.
const HOST_HISTORY_LONE_START = new Date(HOST_HISTORY_END - 3 * 3600_000).toISOString()
const HOST_HISTORY_LONE = [{at: HOST_HISTORY_LONE_START, value: 3.1},
    ...Array.from({length: 180}, (_, i) => ({at: new Date(HOST_HISTORY_END - (179 - i) * 30_000).toISOString(),
        value: Number((1.6 + 0.5 * Math.sin(i / 9)).toFixed(2))}))]
const HOST_HISTORY_LONE_CPUS = [{at: HOST_HISTORY_LONE_START, value: 8}]
// Illustrative memory readings on the same timeline; capacity changes after the gap.
const HOST_MEMORY_GIB = 2 ** 30
const HOST_MEMORY_SAMPLES = HOST_HISTORY_SAMPLES.map((sample, i) => ({...sample, value: (4 + sample.value + i / 320) * HOST_MEMORY_GIB}))
const HOST_MEMORY_CAPACITY = [{at: HOST_MEMORY_SAMPLES[0]!.at, value: 16 * HOST_MEMORY_GIB},
    {at: HOST_MEMORY_SAMPLES[600]!.at, value: 32 * HOST_MEMORY_GIB}]
function galleryHostHistory(metric: string, receive: (reply: HostHistory) => void): () => void {
    const base = {type: 'host_history' as const, v: PROTOCOL_VERSION, request_id: 'gallery', metric, now: new Date(HOST_HISTORY_END).toISOString()}
    receive(metric === 'pool' || metric === 'root'
        ? {...base, samples: HOST_MEMORY_SAMPLES.map(sample => ({...sample, value: sample.value * (metric === 'pool' ? 3 : 12)})), cpus: [], capacity_bytes: [{at: HOST_MEMORY_SAMPLES[0]!.at, value: (metric === 'pool' ? 100 : 200) * HOST_MEMORY_GIB}]}
        : metric === 'swap'
        ? {...base, samples: HOST_MEMORY_SAMPLES.map(sample => ({...sample, value: sample.value / 16})), cpus: [], capacity_bytes: [{at: HOST_MEMORY_SAMPLES[0]!.at, value: 4 * HOST_MEMORY_GIB}]}
        : metric === 'memory'
        ? {...base, samples: HOST_MEMORY_SAMPLES, cpus: [], capacity_bytes: HOST_MEMORY_CAPACITY}
        : {...base, samples: HOST_HISTORY_SAMPLES, cpus: [{at: HOST_HISTORY_SAMPLES[0]!.at, value: 8}]})
    return () => {}
}
const GALLERY_VIEW: FrontPageView = {seq: 1, gathered_at: '2026-12-01', stale: false, stale_reason: null, repos: BREADCRUMB_FAMILY_REPOS, columns: TABLE_COLUMNS, host: HOST_SAMPLE}
const EMPTY_DETAILS: ContainerDetailsView = {...DETAILS_SAMPLE, name: 'sample-stopped', base_image: null, uptime_seconds: null,
    card: {...DETAILS_SAMPLE.card, fresh_tokens: null, cache_read_tokens: null, sessions: [], cpu: {percent: null, limit_cores: null, load_level: 'ok'},
        memory: {used_bytes: null, limit_bytes: null, load_level: 'ok'}, git: {ahead: null, behind: null}, pr: null, inbox_unread: null, warnings: [], network: null}, history: []}

// The menu primitive: icons, a headed group, dividers, a submenu inside a
// submenu, a disabled row, one with the reason it is disabled, and a danger row.
const MENU_SAMPLE: MenuEntry[] = [
    {kind: "group", quick: true, items: [
        {value: "files", shortTitle: "Files", label: "Files", icon: "folder-open", hotkey: "F"},
        {value: "sessions", shortTitle: "Sessions", label: "Sessions", icon: "chat"},
        {value: "tmux", shortTitle: "tmux", label: "Tmux", icon: "job", hotkey: "t"},
        {value: "shell", shortTitle: "Shell", label: "Shell", icon: "job", hotkey: "s"},
        {value: "outbox", shortTitle: "Outbox", label: "Outbox (2 pending)", icon: "outbox", hotkey: "o"},
        {value: "mounts", shortTitle: "Mounts", label: "Mounts", icon: "folder-open", hotkey: "m"},
    ]},
    {kind: "group", heading: "Git", items: [
        {value: "pull", label: "Send commits to host", icon: "download"},
        {value: "update", label: "Update from base", icon: "sync"},
        {value: "diff", label: "Show diff", icon: "difference", disabled: true},
        {value: "loose", label: "Network: loose", icon: "lock-open", disabled: true, hint: "disabled for remote use: remote.web.network is off"},
    ]},
    {kind: "group", items: [
        {kind: "submenu", label: "More", icon: "more-horiz", items: [
            {kind: "submenu", label: "Snapshots", icon: "photo-camera", items: [
                {value: "list", label: "List snapshots", icon: "all"},
                {value: "restore", label: "Restore snapshot…", icon: "history", variant: "danger"},
            ]},
            {value: "rename", label: "Rename…", icon: "edit"},
        ]},
    ]},
    {kind: "group", items: [
        {value: "stop", label: "Stop", icon: "stopped"},
        {value: "destroy", label: "Destroy", icon: "delete", variant: "danger"},
    ]},
]
const SHAPES = ["extra-small", "small", "medium", "large", "extra-large", "full"]

function typeStyle(token: string): Record<string, string> {
    return {
        fontSize: `var(--md-type-${token}-size)`,
        lineHeight: `var(--md-type-${token}-line-height)`,
        fontWeight: `var(--md-type-${token}-weight)`,
    }
}
const COMPACT_QUOTA_SAMPLES: (QuotaReading & {current?: boolean})[] = [
    {agent: 'claude', account: 'main@example.test#12345678', display_label: 'main', current: true, group: 'shared', repos: [], containers: [], observed_at: '2026-12-04T11:57:00Z', windows: [{name: 'five_hour', used_percentage: 42, resets_at: '2099-01-01T00:00:00Z'}, {name: 'seven_day', used_percentage: 61, resets_at: '2099-01-01T00:00:00Z'}]},
    {agent: 'claude', account: 'build-automation.shared-account@example.test#23456789', display_label: 'build-automation.shared-account', group: 'shared', repos: [], containers: [], observed_at: '2026-12-04T11:57:00Z', windows: [{name: 'five_hour', used_percentage: 95, resets_at: '2099-01-01T00:00:00Z'}, {name: 'seven_day', used_percentage: 93, resets_at: '2099-01-01T00:00:00Z'}]},
    {agent: 'codex', account: 'weekly only', display_label: 'weekly only', group: null, repos: [], containers: [], observed_at: '2026-12-04T11:57:00Z', windows: [{name: 'seven_day', used_percentage: 93, resets_at: '2099-01-01T00:00:00Z'}]},
    {agent: 'claude', account: 'No observation', display_label: 'No observation', group: null, repos: [], containers: [], observed_at: '2026-12-04T11:57:00Z', windows: []},
    {agent: 'claude', account: 'Expired', display_label: 'Expired', group: null, repos: [], containers: [], observed_at: '2026-12-04T11:57:00Z', windows: [{name: 'five_hour', used_percentage: 95, resets_at: '2026-12-04T11:59:00Z'}]},
]
const STRIP_QUOTA: (QuotaReading & {current: boolean})[] = [{
    ...COMPACT_QUOTA_SAMPLES[0]!, current: true, windows: [
        {name: 'five_hour', used_percentage: 92, resets_at: '2099-01-01T00:00:00Z'},
        {name: 'seven_day', used_percentage: 63, resets_at: '2099-01-01T00:00:00Z'},
    ],
}]

const gallery = ref<HTMLElement>()
useWholePixelGroups(gallery)
</script>

<template>
    <main ref="gallery" class="gallery">
        <h1 class="gallery-title">Design system</h1>
        <div class="panels">
            <template v-for="palette in PALETTES" :key="palette.id">
            <template v-for="theme in THEMES" :key="theme.id">
                <section
                    v-for="profile in PROFILES"
                    :key="`${palette.id}-${theme.id}-${profile.id}`"
                    class="panel"
                    :data-theme="theme.id"
                    :data-palette="palette.id"
                    :data-profile="profile.id"
                    :aria-label="`${palette.label} palette, ${theme.label} theme, ${profile.label} profile`"
                >
                    <h2 class="panel-title">{{ palette.label }} palette, {{ theme.label }} theme, {{ profile.label }} profile</h2>

                    <div v-for="group in COLOUR_GROUPS" :key="group.title" class="group">
                        <h3 class="group-title">{{ group.title }}</h3>
                        <ul class="swatches">
                            <li v-for="role in group.roles" :key="role" class="swatch-item">
                                <span
                                    class="swatch"
                                    :data-token="`--md-${role}`"
                                    :style="{background: `var(--md-${role})`}"
                                ></span>
                                <code class="swatch-name">--md-{{ role }}</code>
                            </li>
                        </ul>
                    </div>

                    <div class="group" data-group="scrollbars">
                        <h3 class="group-title">Scrollbars</h3>
                        <div class="scrollbar-sample" tabindex="0" aria-label="Scrollable sample">
                            <p v-for="n in 8" :key="n">Scrollable content {{ n }}</p>
                        </div>
                    </div>

                    <div class="group">
                        <h3 class="group-title">Type scale</h3>
                        <p v-for="role in TYPE_ROLES" :key="role.token" class="type-sample" :style="typeStyle(role.token)">
                            {{ role.label }} <code class="swatch-name">--md-type-{{ role.token }}</code>
                        </p>
                    </div>

                    <div class="group">
                        <h3 class="group-title">Icons</h3>
                        <p class="swatch-name">
                            <a :href="iconLicence">Material Symbols licence</a>
                            · <a :href="iconNotice">Source and attribution</a>
                        </p>
                        <p class="swatch-item" role="group" aria-label="Icon sizes">
                            <Icon v-for="size in (['small', 'medium', 'large'] as const)" :key="size"
                                name="settings" :size="size" />
                            <span class="swatch-name">small / medium / large</span>
                        </p>
                        <ul class="swatches">
                            <li v-for="name in ICON_NAMES" :key="name" class="swatch-item">
                                <Icon :name="name" :label="name" />
                                <code class="swatch-name">{{ name }}</code>
                            </li>
                        </ul>
                    </div>

                    <div class="group">
                        <h3 class="group-title">Keys</h3>
                        <p class="samples"><kbd>Ctrl</kbd><kbd>K</kbd><kbd>Shift</kbd><kbd>Enter</kbd></p>
                    </div>

                    <div class="group">
                        <h3 class="group-title">Buttons</h3>
                        <div class="samples">
                            <template v-for="variant in BUTTON_VARIANTS" :key="variant">
                                <Button :variant="variant">{{ variant }}</Button>
                                <Button :variant="variant" disabled>{{ variant }} disabled</Button>
                            </template>
                        </div>
                        <div class="samples">
                            <Button variant="primary" icon="add">New container</Button>
                            <Button variant="tonal" icon="settings">Settings</Button>
                        </div>
                        <div class="samples">
                            <IconButton icon="menu" label="Menu" />
                            <IconButton icon="close" label="Close" />
                            <IconButton icon="delete" label="Discard answers" variant="danger" />
                            <IconButton icon="menu" label="Menu (tonal)" variant="tonal" />
                            <IconButton icon="question" label="Back to questions (attention)" variant="attention" />
                            <IconButton icon="settings" label="Settings (tonal, disabled)" variant="tonal" disabled />
                            <IconButton icon="settings" label="Settings (disabled)" disabled />
                            <IconButton icon="chat" label="Message agent (row target)" variant="tonal" target="row" />
                        </div>
                    </div>

                    <div class="group" data-group="list-cells">
                        <h3 class="group-title">List cells</h3>
                        <div class="samples">
                            <ListCell v-for="[column, text] in LIST_CELLS" :key="column" :column="column" :text="text" :row="LIST_CELL_SAMPLE" />
                            <ListCell column="cpu" text="42%" display-mode="number" :row="LIST_CELL_SAMPLE" />
                            <ListCell column="mem_pct" text="50%" display-mode="bar" :row="LIST_CELL_SAMPLE" />
                            <ListCell column="context" text="30% Optimize" display-mode="bar" :row="{...LIST_CELL_SAMPLE, card: {...LIST_CELL_SAMPLE.card!, context: CONTEXT_SAMPLES.optimize}}" />
                            <ListCell v-for="[level, text] in LIST_CONTEXTS" :key="level" column="context" :text="text" :row="{...LIST_CELL_SAMPLE, card: {...LIST_CELL_SAMPLE.card!, context: CONTEXT_SAMPLES[level]}}" />
                            <Menu label="Sample column display" :items="[{kind: 'group', heading: 'Display', selected: 'both', items: [{value: 'number', label: 'Number'}, {value: 'bar', label: 'Bar'}, {value: 'both', label: 'Both'}]}]">
                                <template #trigger><IconButton icon="menu" label="Sample column display" compact /></template>
                            </Menu>
                            <ListCell column="agent" text="" :row="{...LIST_CELL_SAMPLE, card: {...LIST_CELL_SAMPLE.card!, sessions: [], sessions_known: false}}" />
                            <ListCell column="state" text="Stopped" :row="{...LIST_CELL_SAMPLE, state: 'Stopped', phase: null}" />
                            <ListCell column="state" text="Booting" :row="{...LIST_CELL_SAMPLE, phase: 'booting'}" />
                            <ListCell column="state" text="" :row="{...LIST_CELL_SAMPLE, create_phase: 'cloning repository'}" />
                        </div>
                    </div>
                    <div class="group" data-group="quota">
                        <h3 class="group-title">Quota</h3>
                        <QuotaRow v-for="sample in [42, null, 95]" :key="String(sample)" :now="1796313600000" :row="{agent: 'claude', account: sample === null ? 'Unknown' : sample >= 90 ? 'High' : 'Known', display_label: sample === null ? 'Unknown' : sample >= 90 ? 'High' : 'Known', group: 'shared', repos: [], containers: [], observed_at: '2026-01-01T00:00:00Z', windows: sample === null ? [] : [{name: 'five_hour', used_percentage: sample, resets_at: '2099-01-01T00:00:00Z'}]}" />
                    </div>
                    <div class="group" data-group="compact-quota">
                        <h3 class="group-title">Compact quota</h3>
                        <CompactQuotaList :now="1796385600000" :rows="COMPACT_QUOTA_SAMPLES.slice(0, 3).filter(row => row.current || row.agent === 'codex')" action />
                        <CompactQuotaList :now="1796385600000" :rows="COMPACT_QUOTA_SAMPLES" />
                    </div>
                    <div class="group" data-group="skeleton">
                        <h3 class="group-title">Skeleton</h3>
                        <Skeleton />
                        <Skeleton variant="text" />
                    </div>
                    <div class="group" data-group="notification-trigger">
                        <h3 class="group-title">Notification trigger</h3>
                        <div class="samples">
                            <MenuButton label="Menu, quiet" />
                            <MenuButton label="Menu, 1 archived notification" />
                            <MenuButton label="Menu, 1 question waiting" severity="attention" />
                            <MenuButton label="Menu, 1 failed" severity="failed" />
                            <MenuButton label="Menu, 1 running" running />
                            <MenuButton label="Menu, 1 running, 1 question waiting" running severity="attention" />
                            <MenuButton label="Menu (tonal), 1 failed" variant="tonal" severity="failed" />
                            <Spinner label="running sample" />
                            <IconButton icon="delete-sweep" label="Dismiss all (8)" />
                            <IconButton icon="delete-sweep" label="Dismiss all (8)" disabled />
                        </div>
                        <div class="samples">
                            <NotificationMark v-for="kind in (['running', 'question', 'waiting', 'message', 'failed', 'done'] as const)" :key="kind" :kind="kind" />
                        </div>
                        <FilterChips v-model="notificationFilter" label="Filter notifications sample" :options="[{value: 'all', label: 'All'}, {value: 'running', label: 'Running', count: 2}, {value: 'questions', label: 'Questions', count: 1}, {value: 'failed', label: 'Failed', count: 1}]" />
                    </div>

                    <div class="group" data-group="notification-settings">
                        <h3 class="group-title">Notification settings</h3>
                        <NotificationSettingsTable :settings="defaultNotificationSettings()" desktop-disabled />
                    </div>
                    <div class="group" data-group="notification-rows">
                        <h3 class="group-title">Notification rows</h3>
                        <ul class="notification-rows-sample">
                            <ListRow title="Merge child-3?" secondary="orchestrator · merge child-3">
                                <template #leading><NotificationMark kind="question" label="question" /></template>
                                <template #trailing><NotificationTime at="2026-12-03T15:58:00Z" :now="1796313600000" /><NotificationRowControls title="Merge child-3?" :items="[{value: 'answer', label: 'Answer', icon: 'chat'}, {value: 'log', label: 'Show log', icon: 'article'}]" stop dismissable /></template>
                            </ListRow>
                            <ListRow title="Review ready" secondary="The agent has finished its report.">
                                <template #leading><NotificationMark kind="message" label="message" /></template>
                                <template #trailing><NotificationTime at="2026-12-03T15:58:00Z" :now="1796313600000" /><NotificationRowControls title="Review ready" :items="[{value: 'open', label: 'Open', icon: 'open-in-new'}]" dismissable /></template>
                            </ListRow>
                            <ListRow title="destroy feat-x" secondary="running · feat-x">
                                <template #leading><NotificationMark kind="running" label="running" /></template>
                                <template #trailing><NotificationTime at="2026-12-03T15:58:00Z" :now="1796313600000" /><NotificationRowControls title="destroy feat-x" :items="[{value: 'log', label: 'Show log', icon: 'article'}]" stop :dismissable="false" /></template>
                            </ListRow>
                            <ListRow title="fork review-2" secondary="disk quota">
                                <template #leading><NotificationMark kind="failed" label="failed" /></template>
                                <template #trailing><NotificationTime at="2026-12-03T15:58:00Z" :now="1796313600000" /><NotificationRowControls title="fork review-2" :items="[{value: 'log', label: 'Show log', icon: 'article'}]" dismissable /></template>
                            </ListRow>
                        </ul>
                        <NotificationArchive v-model:open="archiveOpen[`${palette.id}-${theme.id}-${profile.id}`]" :count="2">
                        <ul class="notification-rows-sample">
                            <ListRow title="Build finished" secondary="A long notification detail that wraps across multiple lines and remains fully available in its tooltip when the row is clamped." clamp-secondary>
                                <template #leading><NotificationMark kind="done" label="finished" /></template>
                                <template #trailing><NotificationTime at="2026-12-03T15:58:00Z" :now="1796313600000" /><NotificationRowControls title="Build finished" :items="[{value: 'open', label: 'Open', icon: 'open-in-new'}]" dismissable /></template>
                            </ListRow>
                            <ListRow title="git pull child-1" secondary="done · child-1">
                                <template #leading><NotificationMark kind="done" label="finished" /></template>
                                <template #trailing><NotificationTime at="2026-12-03T15:58:00Z" :now="1796313600000" /><NotificationRowControls title="git pull child-1" :items="[]" dismissable /></template>
                            </ListRow>
                        </ul>
                        </NotificationArchive>
                    </div>

                    <div class="group">
                        <h3 class="group-title">Send controls</h3>
                        <div class="samples">
                            <SendControl label="Send answers sample" />
                            <SendControl label="Press Enter again to send" icon-only armed />
                            <SendControl label="Retry answers sample" error="Agent terminal is busy" />
                            <SendControl label="Sending answers sample: Sending…" description="Sending…" icon-only busy disabled />
                            <SendControl label="Sending message sample: Waiting for transcript" description="Waiting for transcript" icon-only busy disabled />
                            <SendControl label="Retry message sample" icon-only error="Agent terminal is busy" />
                            <SendControl label="Unavailable message sample" icon-only disabled error="Not connected — reconnecting…" />
                        </div>
                    </div>

                    <div class="group" data-group="pending-actions">
                        <h3 class="group-title">Pending actions</h3>
                        <div class="pending-sample"><MenuButton label="Actions, working" running /><BusyPill label="Restarting…" /></div>
                        <div class="pending-sample"><MenuButton label="Actions, Merging into dev…" running /><BusyPill label="Merging into dev…" /></div>
                    </div>
                    <div class="group" data-group="actions">
                        <h3 class="group-title">Queue entries</h3>
                        <QueueEntry v-for="(state, index) in ['running', 'awaiting', 'done', 'failed', 'interrupted', 'cancelled']" :key="state"
                            :entry="{entry_id: index, argv: ['jailbee', 'restart', 'sample'], target: 'sample', origin: 'Terminal dashboard', state, finished: index > 1, output: index === 2 ? '' : 'Preparing workspace\nStarting container\nWaiting for service\nService ready\n', error: state === 'failed' ? 'Service failed to start' : null}"
                            origin-label="Terminal dashboard" :question="state === 'awaiting' ? 'Restart container?' : undefined" :expanded="state === 'failed'" :new-output="state === 'running'" />
                        <QueueEntry :entry="{entry_id: 7, argv: ['stop', 'sample-refused'], target: 'sample-refused', origin: 'Phone', state: 'failed', finished: true, refused: 'Command refused by remote policy'}" origin-label="Phone" />
                    </div>
                    <div class="group" data-group="mermaid-diagrams">
                        <h3 class="group-title">Mermaid diagrams</h3>
                        <pre class="diagram-sample" data-mermaid><code>graph LR
    A[Plan] --&gt; B[Build]</code></pre>
                    </div>
                    <div class="group" data-group="syntax-highlighting">
                        <h3 class="group-title">Syntax highlighting</h3>
                        <pre class="highlight"><code><span class="k">def</span> <span class="nf">render</span><span class="p">(</span><span class="n">name</span><span class="p">):</span>
    <span class="c1"># Render the selected source</span>
    <span class="k">return</span> <span class="s">"Hello"</span> <span class="o">+</span> <span class="n">name</span></code></pre>
                    </div>
                    <div class="group" data-group="command-output">
                        <h3 class="group-title">Command output</h3>
                        <CommandOutput :text="'\u001b[1mPreparing workspace\u001b[0m\n\u001b[31mConflict\u001b[0m\n\u001b[32mReady\u001b[0m\n\u001b[33mWarning\u001b[0m\n\u001b[34mFetching\u001b[0m \u001b[35mPR\u001b[0m \u001b[36mNetwork\u001b[0m'" />
                        <CommandOutput :text="'\u001b[44;97;1mHighlighted output\u001b[0m\nPlain output'" />
                        <CommandOutput diff :text="'diff --git a/example.py b/example.py\n--- a/example.py\n+++ b/example.py\n@@ -1 +1 @@\n-old value\n+new value\n unchanged'" />
                        <CommandOutput text="Publication complete" />
                        <QueueEntry :entry="{entry_id: 99, argv: ['merge', 'sample'], target: 'sample', origin: 'Phone', state: 'awaiting', finished: false, output: 'Merging sample into dev\nCONFLICT: example.py'}" origin-label="this browser" expanded>
                            <CommandQuestion :prompt="{id: 3, kind: 'choose_one', question: 'The merge stopped on a conflict. What now?', options: [{id: 'agent', title: 'Hand the conflict to the container agent', label: 'agent'}, {id: 'abort', title: 'Abort the merge', label: 'abort'}], default: 'agent'}" />
                        </QueueEntry>
                        <Button>Continue in background</Button>
                    </div>
                    <div class="group">
                        <h3 class="group-title">Actions</h3>
                        <MenuRowList :rows="menuRows(MENU_SAMPLE.slice(0, 1))" />
                        <MenuRowList :rows="menuRows([{value: 'unavailable-sample', label: 'Unavailable action', disabled: true, hint: 'Not available remotely'}])" />
                        <SelectionBar :count="2" :actions="[{verb: 'restart', label: 'Restart'}, {verb: 'stop', label: 'Stop'}, {verb: 'git pull', label: 'Send commits to host'}, {verb: 'destroy', label: 'Destroy…', danger: true}]" />
                        <SelectionBar :count="0" :actions="[]" />
                        <CommandQuestion v-for="kind in (['confirm', 'choose_one', 'choose_many', 'text', 'secret'] as const)" :key="kind"
                            :prompt="{id: 1, kind, question: kind === 'confirm' ? 'Destroy sample?' : kind === 'secret' ? 'Access token' : 'Choose a target', options: [{id: 'dev', title: 'Development', label: 'dev'}, {id: 'main', title: 'Main', label: 'main'}], default: kind === 'confirm' ? false : kind === 'choose_many' ? ['dev'] : kind === 'secret' ? '' : 'dev', destructive: kind === 'confirm'}" />
                        <CommandQuestion :prompt="{id: 2, kind: 'text', question: 'New name', options: []}" :can-answer="false" reason="Answer in a local dashboard" />
                        <CommandQuestion :prompt="{id: 4, kind: 'text', question: 'Waiting for answer acceptance', options: [], default: 'sample'}" pending />
                        <CommandQuestion :prompt="{id: 6, kind: 'text', question: 'Base branch (current: main)', options: [], completions: ['develop', 'main', 'release/2.1'], must_match: true}" />
                        <CommandQuestion :prompt="{id: 5, kind: 'text', question: 'Correct the container name', options: [], default: 'invalid name', error: 'Enter a valid container name'}" />
                        <ActionMenu label="Actions for sample" :items="[
                            {id: 'files', label: 'Files', section: '', danger: false, icon: 'files'},
                            {id: 'sessions', label: 'Sessions', section: '', danger: false, icon: 'sessions'},
                            {id: 'outbox', label: 'Outbox', section: '', danger: false, icon: 'outbox'},
                            {label: 'Git', icon: 'git', items: [{id: 'diff', label: 'Show diff', section: '', danger: false, icon: 'git-diff'}]},
                            {label: 'PR', icon: 'pull-request', items: [{id: 'pr', label: 'Create PR', section: '', danger: false, icon: 'pr-push'}]},
                            {label: 'Lifecycle', icon: 'lifecycle', items: [
                                {id: 'restart', label: 'Restart', section: '', danger: false, icon: 'restart'},
                                {id: 'destroy', label: 'Destroy', section: '', danger: true, icon: 'destroy'},
                            ]},
                            {label: 'Network', icon: 'network', items: [{id: 'network', label: 'Strict', section: '', danger: false, icon: 'network-strict'}]},
                            {id: 'rename', label: 'Rename…', section: '', danger: false, icon: 'rename'},
                            {label: 'Snapshots', icon: 'snapshot', items: [{id: 'snapshot', label: 'Restore snapshot…', section: '', danger: true, icon: 'restore'}]},
                            {label: 'Services', icon: 'service', items: [{id: 'service', label: 'Follow service logs…', section: '', danger: false, icon: 'logs'}]},
                        ]" />
                    </div>
                    <div class="group">
                        <h3 class="group-title">Switches</h3>
                        <div class="samples">
                            <Switch :model-value="true" label="On" />
                            <Switch :model-value="false" label="Off" />
                            <Switch :model-value="true" label="On, disabled" disabled />
                            <Switch :model-value="false" label="Off, disabled" disabled />
                        </div>
                    </div>

                    <div class="group">
                        <h3 class="group-title">Status chips</h3>
                        <div><OutboxKindChip kind="pr" /> <OutboxKindChip kind="issue" /></div>
                        <TabStrip v-model="sampleTab" label="Sample Outbox tabs" :tabs="[{value: 'pending', label: 'Pending', count: 4}, {value: 'sent', label: 'Sent', count: 3}]" />
                        <div class="samples">
                            <StatusChip v-for="status in STATUS_NAMES" :key="status" :status="status" />
                            <StatusChip status="error" label="API error: overloaded" />
                            <StatusChip status="unknown" label="Error" />
                            <StatusChip status="idle" label="idle 5m" emphasis />
                            <StatusChip status="busy" label="working" pulse />
                            <StatusChip status="running" plain>running · 3 h</StatusChip>
                            <StatusChip v-for="status in STATUS_NAMES" :key="`icon-${status}`" :status="status" icon-only />
                            <StatusChip v-for="status in STATUS_NAMES" :key="`bare-${status}`" :status="status" bare />
                            <StatusChip status="stopped" action aria-label="stopped, lifecycle" />
                            <StatusChip status="running" icon-only action aria-label="running, lifecycle" />
                        </div>
                    </div>

                    <div class="group">
                        <h3 class="group-title">Outbox</h3>
                        <OutboxGallery />
                    </div>

                    <div class="group">
                        <h3 class="group-title">Session pills</h3>
                        <div class="samples">
                            <SessionPill v-for="state in ['waiting', 'error:quota', 'busy', 'shell', 'idle']" :key="state" :state="state" :age="125" agent="claude" />
                            <SessionPill state="idle" :age="240" recent-idle agent="claude" />
                            <SessionPill state="mystery" :age="null" />
                            <SessionPill state="waiting" :age="360" cache="cooling" :cache-age="252" agent="claude" />
                            <SessionPill state="idle" :age="2400" cache="cold" :cache-age="2400" agent="claude" />
                            <SessionPillPlaceholder />
                        </div>
                    </div>

                    <div class="group" data-group="agent-pills">
                        <h3 class="group-title">Agent pills</h3>
                        <p>One session: its state at a fixed place, and how long it has lasted. Several: the most urgent marks and a count. None, and unknown.</p>
                        <div class="samples agent-pill-samples">
                            <AgentPill v-for="reading in AGENT_READINGS" :key="reading.state + reading.age" :sessions="[reading]" />
                            <AgentPill :sessions="[AGENT_READINGS[2]!]" choice />
                            <AgentPill :sessions="AGENT_READINGS.slice(0, 2)" />
                            <AgentPill :sessions="AGENT_READINGS" />
                            <AgentPill :sessions="[]" />
                            <AgentPill :sessions="[]" unknown />
                        </div>
                    </div>

                    <div class="group">
                        <h3 class="group-title">Page summary</h3>
                        <RepoCounts :waiting="2" :working="3" :error="1" />
                    </div>

                    <div class="group">
                        <h3 class="group-title">Container cards</h3>
                        <ul class="rows"><ContainerCard prefix="sample" v-for="sample in CARD_SAMPLES" :key="sample.name" :row="{...sample, name: `${sample.name}-${palette.id}-${theme.id}-${profile.id}`}" :child-marker="!!sample.child" />
                            <ContainerCard prefix="sample" :row="{...CARD_SAMPLES[1]!, name: 'sample-children', short_name: 'orchestrator', cells: ['orchestrator'], child_count: 3, active_child_count: 2, child_states: {working: 2, done: 1}, card: {...CARD_SAMPLES[1]!.card!, sessions: []}}" />
                            <ContainerCard prefix="sample" :row="{...CARD_SAMPLES[5]!, name: 'sample-creating', short_name: 'new-container', cells: ['new-container'], phase: 'job', create_phase: 'cloning'}" />
                        </ul>
                        <h4 class="sample-title">Selected in a family</h4>
                        <div style="background: color-mix(in srgb, var(--md-primary-container) 35%, transparent); padding: var(--md-space-8); border-radius: var(--md-shape-medium)">
                            <ul class="rows"><ContainerCard prefix="sample" :row="{...CARD_SAMPLES[0]!, name: 'sample-selected-parent', short_name: 'selected-parent', cells: ['selected-parent'], orchestrator: true}" selecting selected /><ContainerCard prefix="sample" :row="{...CARD_SAMPLES[1]!, name: 'sample-selected-child', short_name: 'selected-child', cells: ['selected-child'], orchestrator: false}" selecting selected /><ContainerCard prefix="sample" :row="{...CARD_SAMPLES[2]!, name: 'sample-unselected-child', short_name: 'unselected-child', cells: ['unselected-child'], orchestrator: false}" selecting /></ul>
                        </div>
                        <h4 class="sample-title">Menu row</h4>
                        <ul class="rows"><ContainerCard :row="{...CARD_SAMPLES[0]!, child: {orchestrator: null, orchestrator_short_name: 'orch', state: 'working', runner: 'codex/opus'}}" prefix="sample" breadcrumb /></ul>
                    </div>

                    <div class="group" data-group="container-card-fixed">
                        <h3 class="group-title">Fixed container cards</h3>
                        <p>Busy data, a running operation, an open conflict, nothing known, nothing applicable, and a child awaiting readings.</p>
                        <GalleryDashboard :view="GALLERY_VIEW" :menus="{}" :cards="FIXED_CARD_ACTIONS" :sections="CONTEXT_MENU_SECTIONS" :settings="GALLERY_VIEW_SETTINGS">
                            <ul class="rows"><ContainerCard v-for="sample in FIXED_CARD_SAMPLES" :key="sample.name" :row="sample" prefix="sample" :child-marker="!!sample.child" /></ul>
                        </GalleryDashboard>
                    </div>

                    <div class="group" data-group="stale-state">
                        <h3 class="group-title">Last known state</h3>
                        <p>The card keeps its readings, places and views; its boundary is dashed and its runs are closed with the reason.</p>
                        <StaleNotice :reason="NOT_CONNECTED" />
                        <StaleNotice reason="refresh failed: incus is not responding" />
                        <GalleryDashboard :view="{...GALLERY_VIEW, stale: true, stale_reason: 'refresh failed: incus is not responding'}" :menus="{}" :cards="FIXED_CARD_ACTIONS" :sections="CONTEXT_MENU_SECTIONS" :settings="GALLERY_VIEW_SETTINGS">
                            <ul class="rows"><ContainerCard v-for="(sample, index) in FIXED_CARD_SAMPLES.slice(0, 2)" :key="sample.name" :row="sample" prefix="sample" :context="index === 1" /></ul>
                        </GalleryDashboard>
                    </div>

                    <div class="group" data-group="card-readings">
                        <h3 class="group-title">Card readings</h3>
                        <p>Meters with and without a level, a limit or a cooling cache; mount letters by time left; changed lines, pull requests, children and counts.</p>
                        <div class="sample-row"><span v-for="(meter, index) in METERS" :key="index" class="meter-sample"><Meter v-bind="meter">1.35/2</Meter></span></div>
                        <div class="sample-row"><MountLetter v-for="mount in EXCEPTIONS_SAMPLE.mounts" :key="mount.kind" :mount="mount" /><MountLetter :mount="EXCEPTIONS_SAMPLE.mounts[0]!" :known="false" /></div>
                        <div class="sample-row"><ChangeCount sign="Δ" diff="+120 -4" /><ChangeCount sign="WT" diff="clean" /><ChangeCount sign="Δ" diff="+124780 -8427" /><ChangeCount sign="WT" :diff="null" /><ChangeCount sign="WT" :diff="null" :applicable="false" /></div>
                        <div class="sample-row"><PrBadge v-for="state in PR_STATES" :key="String(state)" :pr="{number: 42, state}" plain /></div>
                        <div class="sample-row"><ChildSummary :active="3" :total="7" :waiting="1" :errors="1" /><ChildSummary :active="64" :total="128" :waiting="null" :errors="0" /><CountBadge icon="mail" :count="3" /><CountBadge icon="outbox" :count="128" /><CountBadge icon="mail" :count="null" /></div>
                    </div>

                    <div class="group" data-group="card-targets">
                        <h3 class="group-title">Card targets</h3>
                        <p>Every cell is one target. Hover, focus or long-press a cell to inspect it.</p>
                        <ul class="rows"><li class="card-target-sample ui-card-targets">
                            <CardTarget to="/ui" label="Open billing-session-refresh-api" underline><span>billing…api</span></CardTarget>
                            <CardTarget action label="Conversation" :hint="'Claude · waiting for 14 min\nOpen the transcript'">◆ 14m</CardTarget>
                            <Menu label="Mount actions" :items="[{value: 'extend', label: 'Extend docker'}, {value: 'detach', label: 'Detach docker'}]">
                                <template #trigger><CardTarget action label="Mounts" hint="docker, 14 min left">D 14m</CardTarget></template>
                            </Menu>
                            <CardTarget label="Children" hint="2 active of 5">2/5</CardTarget>
                            <CardTarget action label="CPU" hint="1.35 of 2 cores">1.35/2<template #preview><ResourceSparkline label="CPU" unit="%" :value="40" :limit="200" :samples="[{at: '2026-12-01T10:00:00Z', value: 10}, {at: '2026-12-01T10:00:30Z', value: 60}, {at: '2026-12-01T10:01:00Z', value: 40}]" /></template></CardTarget>
                            <CardTarget action disabled label="Network" hint="Changing the network is disabled for remote use">Strict</CardTarget>
                        </li></ul>
                    </div>

                    <div class="group" data-group="card-part-hover">
                        <h3 class="group-title">Card part hover</h3>
                        <GalleryDashboard :view="GALLERY_VIEW" :menus="{}" :cards="{'sample-part': [{id: 'part-mounts', label: 'Mounts', section: '', danger: false, view: 'mounts', quick: 'mounts'}]}" :sections="CONTEXT_MENU_SECTIONS" :settings="GALLERY_VIEW_SETTINGS">
                            <ul class="rows"><ContainerCard prefix="sample" :row="{...CARD_SAMPLES[0]!, name: 'sample-part'}" /></ul>
                        </GalleryDashboard>
                    </div>

                    <div class="group" data-group="file-path-headers">
                        <h3 class="group-title">File path headers</h3>
                        <FilePathHeader path="/" />
                        <FilePathHeader path="/notes.md" />
                        <FilePathHeader path="/repo/docs/guides/setup.md" :href="path => `#/containers/sample-reader/files${path}`" @navigate="() => {}" />
                        <FilePathHeader path="/repo/a-very-long-directory-name-for-a-narrow-panel/a-very-long-file-name-that-needs-truncation.md" :href="path => `#/containers/sample-reader/files${path}`" @navigate="() => {}" />
                    </div>

                    <div class="group" data-group="table-headers">
                        <h3 class="group-title">Table headers</h3>
                        <GalleryDashboard :view="GALLERY_VIEW" :menus="GALLERY_MENUS" :sections="CONTEXT_MENU_SECTIONS" :settings="GALLERY_VIEW_SETTINGS">
                            <ContainerList :columns="TABLE_COLUMNS" :repos="TABLE_REPOS" :sortable="TABLE_SORTABLE" :folded="TABLE_EMPTY" :context="TABLE_EMPTY" sort-field="cpu" sort-desc :selection-enabled="false" :selecting="false" :selected="[]" />
                        </GalleryDashboard>
                    </div>
                    <div class="group" data-group="title-bar">
                        <h3 class="group-title">Title bar</h3>
                        <GalleryDashboard :view="GALLERY_VIEW" :menus="GALLERY_MENUS" :sections="CONTEXT_MENU_SECTIONS" :settings="GALLERY_VIEW_SETTINGS">
                            <div class="title-bar-sample"><TitleBar title="Loading container" context="container" /></div>
                            <div class="title-bar-sample"><TitleBar title="Review the signup form" context="container" container="sample-reader" /></div>
                        </GalleryDashboard>
                    </div>
                    <div class="group">
                        <h3 class="group-title">Breadcrumb popups</h3>
                        <MenuRow><SessionTitle title="A long session title keeps its full tooltip while wrapping to two lines instead of making every session menu taller and taller" /></MenuRow>
                        <GalleryDashboard :view="GALLERY_VIEW" :menus="GALLERY_MENUS" :sections="CONTEXT_MENU_SECTIONS" :settings="GALLERY_VIEW_SETTINGS">
                        <div class="breadcrumb-samples">
                            <BreadcrumbPopup label="Logo breadcrumb" level="global" list-repositories :repos="BREADCRUMB_REPOS" :repo="BREADCRUMB_REPO" :items="BREADCRUMB_MENUS.global"><Button variant="text">Logo breadcrumb</Button></BreadcrumbPopup>
                            <BreadcrumbPopup label="Repository breadcrumb" level="repository" :repos="BREADCRUMB_REPOS" :repo="BREADCRUMB_REPO" :items="BREADCRUMB_MENUS.repository"><Button variant="text">Repository breadcrumb</Button></BreadcrumbPopup>
                            <BreadcrumbPopup label="Container breadcrumb" level="container" :repos="BREADCRUMB_REPOS" :repo="BREADCRUMB_REPO" :row="BREADCRUMB_CONTAINER" :items="BREADCRUMB_MENUS.container"><Button variant="text">Container breadcrumb</Button></BreadcrumbPopup>
                            <BreadcrumbPopup label="Orchestrator breadcrumb" level="container" :repos="BREADCRUMB_FAMILY_REPOS" :repo="BREADCRUMB_FAMILY_REPO" :row="BREADCRUMB_ORCHESTRATOR"><Button variant="text">Orchestrator breadcrumb</Button></BreadcrumbPopup>
                            <BreadcrumbPopup label="Child breadcrumb" level="container" :repos="BREADCRUMB_FAMILY_REPOS" :repo="BREADCRUMB_FAMILY_REPO" :row="BREADCRUMB_CHILD"><Button variant="text">Child breadcrumb</Button></BreadcrumbPopup>
                            <BreadcrumbPopup label="Session breadcrumb" level="session" :repos="BREADCRUMB_SESSION_REPOS" :repo="BREADCRUMB_REPO" :row="BREADCRUMB_CONTAINER" :session="{agent: 'claude', id: 'current'}" :items="BREADCRUMB_MENUS.session"><Button variant="text">Session breadcrumb</Button></BreadcrumbPopup>
                        </div>
                        </GalleryDashboard>
                    </div>

                    <div class="group">
                        <h3 class="group-title">Container details</h3>
                        <Dialog title="Container sheet details" placement="sheet" close-label="Close container details">
                            <template #trigger><Button variant="tonal">Open details sheet</Button></template>
                            <ContainerDetails :details="DETAILS_SAMPLE" />
                        </Dialog>
                        <ContainerDetails :details="DETAILS_SAMPLE" />
                        <ContainerDetails :details="EMPTY_DETAILS" />
                        <h4 class="sample-title">Container view disclosures</h4>
                        <ContainerDetails :details="DETAILS_SAMPLE" part="attention" />
                        <Disclosure v-model:open="detailSamples[`${palette.id}-${theme.id}-${profile.id}`]" label="Details" detail="2 exceptions · Uptime 2h · Tokens 124k" />
                        <ContainerDetails v-if="detailSamples[`${palette.id}-${theme.id}-${profile.id}`]" :details="DETAILS_SAMPLE" part="details" />
                        <Disclosure label="Children (2)" :open="childSamples[`${palette.id}-${theme.id}-${profile.id}`] !== false" @update:open="childSamples[`${palette.id}-${theme.id}-${profile.id}`] = $event" />
                        <ul v-if="childSamples[`${palette.id}-${theme.id}-${profile.id}`] !== false" class="rows"><ContainerCard prefix="sample" v-for="sample in CARD_SAMPLES.slice(0, 2)" :key="sample.name" :row="sample" include-ancestors /></ul>
                        <p>Unknown context window</p>
                        <div class="gallery-strips">
                            <ContextBar :context="null" profile="codex" model="opus" change-model @change-model="showModelSample(`${palette.id}-${theme.id}-${profile.id}`, $event)" />
                            <div class="gallery-model-picker"><ModelPicker v-model:open="modelPickerSamples[`${palette.id}-${theme.id}-${profile.id}`]" :choices="sampleModels" current="jb.example.capable" @close-auto-focus="restoreModelSampleFocus" /></div>
                            <ContextBar :context="CONTEXT_SAMPLES.normal" cache="warm" :cache-age="30" agent-state="busy" :agent-age="120" profile="codex" model="opus" :subagents="[{agent_id: 'live', agent_type: 'Explore', description: 'Inspect the code', started_at: '2026-12-11T12:00:00Z', status: 'running'}, {agent_id: 'done', agent_type: 'Plan', description: 'Outline the work', started_at: '2026-12-11T12:00:00Z', ended_at: '2026-12-11T12:01:00Z', status: 'finished'}]" :subagent-route="{prefix: 'work', agent: 'claude', sessionId: 'sample'}" />
                            <ContextBar :context="CONTEXT_SAMPLES.normal" cache="warm" :cache-age="30" agent-state="busy" :agent-age="240" profile="codex" model="opus" :subagents="[{agent_id: 'live', agent_type: 'Explore', description: 'Inspect the code', started_at: '2026-12-11T12:00:00Z', status: 'running'}]" :shells="[{task_id: 'bsuite01', call_id: 'toolu_suite', kind: 'background', description: 'Run the full Python suite', command: 'uv run pytest -q', started_at: '2026-12-11T12:00:00Z', status: 'running'}, {task_id: 'bmon0001', call_id: 'toolu_monitor', kind: 'monitor', description: 'Wait for the suite result', command: 'until grep -q passed out.log; do sleep 20; done', started_at: '2026-12-11T12:00:05Z', status: 'running'}, {task_id: 'blint001', call_id: 'toolu_lint', kind: 'background', description: 'Run linters', command: 'make lint', started_at: '2026-12-11T12:00:00Z', ended_at: '2026-12-11T12:00:40Z', status: 'finished', outcome: 'failed', exit_code: 1}]" :subagent-route="{prefix: 'work', agent: 'claude', sessionId: 'sample'}" />
                            <ContextBar :context="CONTEXT_SAMPLES.normal" cache="warm" :cache-age="30" agent-state="shell" :agent-age="60" profile="codex" model="opus" />
                            <ContextBar :context="CONTEXT_SAMPLES.warning" cache="cooling" :cache-age="750" agent-state="waiting" :agent-age="180" profile="default" model="opus-5.5" :quota="STRIP_QUOTA" />
                            <ContextBar :context="CONTEXT_SAMPLES.optimize" cache="cold" :cache-age="750" agent-state="idle" profile="default" model="opus-5.5" :quota="STRIP_QUOTA" />
                            <ContextBar :context="CONTEXT_SAMPLES.pressure" agent-state="error:rate limit" />
                            <ContextBar :context="CONTEXT_SAMPLES.optimizeNoWindow" agent-state="idle" />
                        </div>
                        <ContextMeter v-for="(sample, name) in CONTEXT_SAMPLES" :key="name" :context="sample" />
                        <AgentTimeline :samples="[{at: '2026-11-27T12:00:00Z', agent_state: 'busy'}, {at: '2026-11-27T12:00:10Z', agent_state: 'waiting'}, {at: '2026-11-27T12:00:20Z', agent_state: 'idle'}, {at: '2026-11-27T12:00:30Z', agent_state: 'shell'}, {at: '2026-11-27T12:00:40Z', agent_state: 'error'}, {at: '2026-11-27T12:00:50Z', agent_state: null}]" />
                    </div>

                    <div class="group">
                        <h3 class="group-title">Metric popover</h3>
                        <p>Hover, focus or long-press a figure; the capture opens it by focus</p>
                        <MetricPopover metric="cpu" :history="METRIC_HISTORY" :percent="42" :limit-cores="2"><Icon name="cpu" size="small" />42%</MetricPopover>
                    </div>

                    <div class="group">
                        <h3 class="group-title">Host bar</h3>
                        <h4 class="sample-title">One-row card</h4>
                        <ContainerCard prefix="sample" :row="CARD_SAMPLES[0]!" density="row" metric="cpu" />
                        <HostBar :host="HOST_SAMPLE" />
                        <HostBar :host="{segments: HOST_SAMPLE.segments.filter(segment => segment.kind !== 'swap')}" />
                    </div>

                    <div class="group" data-group="host-popover">
                        <h3 class="group-title">Host popover</h3>
                        <p>Activate load or memory for history and the busiest containers; swap, pool and disk show history only.</p>
                        <HostBar :host="HOST_SAMPLE" :containers="CARD_SAMPLES" :history="galleryHostHistory" />
                    </div>

                    <div class="group">
                        <h3 class="group-title">Load history states</h3>
                        <h4 class="sample-title">Loading</h4>
                        <div class="load-history-sample"><LoadHistoryChart :samples="null" :cpus="[]" level="ok" :now="HOST_HISTORY_END" /></div>
                        <h4 class="sample-title">Collecting</h4>
                        <div class="load-history-sample"><LoadHistoryChart :samples="[]" :cpus="[]" level="ok" :now="HOST_HISTORY_END" /></div>
                        <h4 class="sample-title">Unavailable</h4>
                        <div class="load-history-sample"><LoadHistoryChart :samples="[]" :cpus="[]" level="ok" :now="HOST_HISTORY_END" error="Load history unavailable" /></div>
                        <h4 class="sample-title">Lone sample</h4>
                        <div class="load-history-sample"><LoadHistoryChart :samples="HOST_HISTORY_LONE" :cpus="HOST_HISTORY_LONE_CPUS" level="ok" :now="HOST_HISTORY_END" /></div>
                    </div>

                    <div class="group">
                        <h3 class="group-title">List rows</h3>
                        <ul class="rows">
                            <ListRow title="dev-plan" secondary="waiting for you · 2 min" selected>
                                <template #trailing><StatusChip status="running" /></template>
                            </ListRow>
                            <ListRow title="fix-issue-165" secondary="autostart 2/4 · dashboard">
                                <template #trailing><StatusChip status="booting" /></template>
                            </ListRow>
                            <ListRow title="feat-reader-chrome" secondary="exit 1 · make web-e2e">
                                <template #trailing>
                                    <StatusChip status="failed" />
                                    <IconButton icon="menu" label="Actions for feat-reader-chrome" />
                                </template>
                            </ListRow>
                            <ListRow title="docs" secondary="Folder · full-row action" action link-label="Open docs" />
                            <ListRow title="guide.html" secondary="Native file link" href="/#/containers/sample-reader/files/guide.html" link-label="Open guide.html" />
                            <ListRow title="Follow live">
                                <template #trailing>
                                    <Switch v-model="followLive[`${palette.id}-${theme.id}-${profile.id}`]" label="Follow live" />
                                </template>
                            </ListRow>
                            <ListRow title="dev-ork" secondary="orchestrator · 3 min"
                                link-label="dev-ork running working orchestrator 3 min"
                                :to="{name: 'gallery', query: {row: 'dev-ork'}}">
                                <p class="row-line">Orchestrator · 2 children</p>
                                <dl class="row-cells">
                                    <div><dt>Sync</dt><dd>↑2</dd></div>
                                    <div><dt>Diff</dt><dd>+12 −3</dd></div>
                                </dl>
                                <template #trailing>
                                    <StatusChip v-for="chip in ORCHESTRATOR_CHIPS" :key="chip.status" v-bind="chip" />
                                    <IconButton icon="menu" label="Actions for dev-ork" />
                                </template>
                            </ListRow>
                            <ListRow wrap context title="A long container name that wraps instead of truncating" secondary="Wrapped title and chips above metadata">
                                <template #trailing><StatusChip status="booting" /></template>
                                <p class="row-line">Orchestrator · 2 children</p>
                            </ListRow>
                            <ListRow title="dev-ork-1" secondary="child · codex" selected
                                :to="{name: 'gallery', query: {row: 'dev-ork-1'}}">
                                <p class="row-line">Child of <router-link
                                    :to="{name: 'gallery', query: {row: 'dev-ork'}}">dev-ork</router-link> · running</p>
                                <template #trailing>
                                    <StatusChip v-for="chip in CHILD_CHIPS" :key="chip.status" v-bind="chip" />
                                </template>
                            </ListRow>
                            <ListRow one-line title="A long container name cut short so its trailing chips and menu stay on the same line" secondary="One line: ellipsis title, trailing at most half the row">
                                <template #trailing>
                                    <StatusChip status="stopped" />
                                    <IconButton icon="menu" label="Actions for the long row" />
                                </template>
                            </ListRow>
                        </ul>
                    </div>

                    <div class="group">
                        <h3 class="group-title">Fields</h3>
                        <div class="field-samples">
                            <Field label="Container name" model-value="dev-plan" help="Use a short, descriptive name." />
                            <Field label="Invalid name" error="A name is required." />
                            <Field label="Disabled field" model-value="read-only" disabled />
                            <Field label="Multiline field" model-value="First line&#10;Second line" multiline />
                            <Select label="Theme" help="Choose a colour theme." v-model="selectedTheme[`${palette.id}-${theme.id}-${profile.id}`]" :options="[
                                {value: 'light', label: 'Light'}, {value: 'dark', label: 'Dark'},
                                {value: 'system', label: 'System', disabled: true}, {value: 'eink', label: 'E-ink'}]" />
                            <Select native label="Native preferences" model-value="hidden" :options="[{value: 'hidden', label: 'Hidden'}, {value: 'shown', label: 'Shown'}]" />
                            <Select label="Disabled select" model-value="light" :options="[{value: 'light', label: 'Light'}]" disabled />
                        </div>
                    </div>

                    <div class="group">
                        <h3 class="group-title">Toasts</h3>
                        <Toast label="Unavailable action" kind="info" detail="Open global config from a local terminal" />
                        <Toast label="Start container" kind="running" show-output />
                        <Toast label="Start container" kind="done" show-output />
                        <Toast label="Publish" kind="question" />
                        <Toast label="Agent needs attention" kind="question" detail="Permission needed" notification />
                        <Toast label="Review ready" kind="message" detail="The agent has finished its report." notification />
                        <Toast label="Restart container" kind="failed" show-output />
                    </div>
                    <div class="group">
                        <h3 class="group-title">Command question</h3>
                            <Dialog title="Command question" maximizable close-label="Later question">
                                <template #trigger><Button>Open command question</Button></template>
                                <CommandQuestion :prompt="{id: 1, kind: 'confirm', question: 'Continue the merge?', detail: 'The current branch is up to date. The merge will preserve commits on both branches.', options: []}" />
                            </Dialog>
                    </div>
                    <div class="group">
                        <h3 class="group-title">Overlays</h3>
                        <div class="samples">
                            <Dialog title="Destroy dev-plan?" description="The container and its uncommitted work are deleted.">
                                <template #trigger><Button>Open centred dialog</Button></template>
                                <template #actions="{close}">
                                    <Button variant="text" @click="close">Cancel</Button>
                                    <Button variant="danger" @click="close">Destroy</Button>
                                </template>
                            </Dialog>
                            <Dialog title="Action output" maximizable fixed>
                                <template #trigger><Button>Open resizable dialog</Button></template>
                                <p>Action output remains readable at either size.</p>
                            </Dialog>
                            <Dialog title="Container settings" description="Preferences for dev-plan." placement="drawer">
                                <template #trigger><Button>Open drawer</Button></template>
                                <Field label="Drawer name" model-value="dev-plan" />
                            </Dialog>
                            <Dialog v-for="placement in (['drawer', 'sheet'] as const)" :key="placement"
                                :title="`Resizable ${placement}`" :placement="placement" maximizable minimizable>
                                <template #trigger><Button>Open resizable {{ placement }}</Button></template>
                                <Field label="Reader note" model-value="Keep this note" />
                                <p v-for="line in 80" :key="line">Line {{ line }}: mounted content keeps its reading position.</p>
                            </Dialog>
                            <Dialog title="Quick preferences" placement="popover" preserve-scroll hide-header close-label="Close preferences">
                                <template #trigger><Button>Open preferences</Button></template>
                                <MenuRow><Field label="Device name" model-value="Reading tablet" /></MenuRow>
                                <MenuRow heading>Containers</MenuRow>
                                <MenuRow action selected>Light theme</MenuRow>
                                <MenuRow action current>Current session</MenuRow>
                                <MenuRow as="label"><span>Follow new messages</span><Switch label="Follow new messages" :model-value="true" /></MenuRow>
                                <MenuRow action section-start>Save preferences</MenuRow>
                            </Dialog>
                            <SessionChooserSample />
                            <SessionChooserSample incomplete />
                            <!-- The headed dropdown uses MenuRow's label-only semantics, unlike preferences headings. -->
                            <Menu label="Container actions" :items="MENU_SAMPLE">
                                <template #trigger><Button>Container actions</Button></template>
                            </Menu>
                            <Menu label="Container actions (in place)" :items="MENU_SAMPLE" submenu-mode="replace">
                                <template #trigger><Button>Container actions (in place)</Button></template>
                            </Menu>
                        </div>
                    </div>

                    <div class="group">
                        <h3 class="group-title">Answer open</h3>
                        <AnswerPanel :set="sampleQuestions" :available="true" />
                    </div>
                    <div class="group">
                        <h3 class="group-title">Answer preview open</h3>
                        <AnswerPanel :set="sampleQuestions" :available="true" preview-text="Q1: a&#10;&#10;Deployment context." />
                    </div>
                    <div class="group">
                        <h3 class="group-title">Answer progress and inline options</h3>
                        <AnswerPanel :set="progressQuestions" :available="true" />
                    </div>
                    <div class="group">
                        <h3 class="group-title">Answer unavailable</h3>
                        <AnswerPanel :set="sampleQuestions" :available="false" />
                    </div>

                    <div class="group">
                        <h3 class="group-title">Answer merged sources</h3>
                        <AnswerPanel :set="mergedQuestions" :available="true" />
                    </div>
                    <div class="group">
                        <h3 class="group-title">Images</h3>
                        <TranscriptImage url="/icon-192.png" />
                        <TranscriptImage url="/icon-192.png" href="/icon-192.png" alt="Linked pasted image" />
                    </div>
                    <div class="group reader-sample">
                        <h3 class="group-title">Reader</h3>
                        <ReaderShortcuts><template #trigger><Button>Keyboard shortcuts</Button></template></ReaderShortcuts>
                        <GalleryDashboard :view="GALLERY_VIEW" :menus="GALLERY_MENUS" :sections="CONTEXT_MENU_SECTIONS" :settings="GALLERY_VIEW_SETTINGS">
                            <SessionContainerCard container="sample-reader" preview="expanded" />
                            <SessionContainerCard container="sample-reader" preview="minimized" :preview-opacity="85" />
                        </GalleryDashboard>
                        <AgentComposer :available="true" :initial-expanded="true" />
                        <AgentComposer :available="true" :initial-expanded="true" :draft="'First line\nSecond line'" />
                        <AgentComposer :available="true" :initial-expanded="true" :draft="'One\nTwo\nThree\nFour\nFive\nSix\nSeven'" />
                        <AgentComposer :available="false" :initial-expanded="true" reason="Session not running" draft="Retained draft" />
                        <AgentComposer :available="true" :initial-expanded="true" :uploads-enabled="true" :attachments="[sampleAttachment, sampleImage]" />
                        <AgentComposer :available="true" :initial-expanded="true" :uploads-enabled="true" :attachments="[sampleAttachment]" :max-file-bytes="2" />
                        <div class="composer-floating-sample">
                            <AgentComposer :available="true" :initial-expanded="false" status="Delivered" />
                        </div>
                        <IncomingComposerSample />
                        <IncomingComposerSample reviewed />
                        <AgentComposer :available="true" :initial-expanded="true" :set="sampleQuestions" draft="Please include the deployment context." />
                        <AnswerPanel :set="progressQuestions" :available="true" preview-text="Q3: a&#10;Q3.1: &#10;Q4: &#10;&#10;Please include the deployment context." partial-warning="1 of 3 answered — press again to send" :partial-armed="true" />
                        <AgentComposer :available="true" :initial-expanded="true" :set="sampleQuestions" :sending="true" />
                        <AnswerCard :answers="[{number: '12', source: null, value: 'b', note: 'After review'}, {number: '13', source: null, value: 'yes', note: null}]" />
                        <div class="transcript">
                            <div class="date-divider">Thu, Dec 10, 2026</div>
                            <TranscriptHeader time="17:42" />
                            <TranscriptEntry kind="user">Make the title bar one row.</TranscriptEntry>
                            <TranscriptEntry>
                                <TranscriptHeader agent time="17:43" />
                                <TranscriptMarkdown container="sample-reader" :html="'<p>I\'ll update the reader.</p><pre><code>make web-test</code></pre>'" />
                            </TranscriptEntry>
                            <TranscriptHeader time="17:45" />
                            <TranscriptEntry kind="user">Check spacing too.</TranscriptEntry>
                        </div>
                        <TranscriptEntry kind="queued">Check the phone layout too.</TranscriptEntry>
                        <CompactionDivider trigger="auto" :pre-tokens="218000" :post-tokens="20000" />
                        <CompactionDivider trigger="manual" />
                        <TranscriptEntry kind="user"><PastedText :html="'<pre>First line\nSecond line\nThird line\nFourth line\nFifth line</pre>'" /><PastedText :html="'<pre>A short paste</pre>'" /><PastedText :html="'<pre>Expanded first line\nSecond line\nThird line\nLast line</pre>'" :open="true" /></TranscriptEntry>
                        <TranscriptEntry kind="user"><TranscriptAttachments :html="'<p>Review these files.</p><p>[attachment: /tmp/jailbee-uploads/session/123-deadbeef-report.txt]\n[attachment: /tmp/jailbee-uploads/session/124-1234abcd-screen.png]</p>'" /></TranscriptEntry>
                        <TranscriptEntry kind="user"><TranscriptAttachments :html="'<p>Read the linked review.</p><p>[attachment: /tmp/jailbee-uploads/session/125-feedbeef-review.txt]</p>'" :text="'Read the linked review.\n[attachment: /tmp/jailbee-uploads/session/125-feedbeef-review.txt]'" /></TranscriptEntry>
                        <TranscriptEntry>I'll update the reader and run the suite.</TranscriptEntry>
                        <TranscriptEntry><p class="question-highlight"><span data-question-option="a" class="question-option-selected">a) Use <code>deploy</code> and <a href="#"><code>src/app.py</code></a></span></p></TranscriptEntry>
                        <TranscriptEntry kind="user" meta>Agent context</TranscriptEntry>
                        <TranscriptEntry kind="thinking">Considering the next step.</TranscriptEntry>
                        <TranscriptEntry kind="orphan">An unattached tool result.</TranscriptEntry>
                        <Button variant="text" truncate>A long prompt excerpt that stays on one line instead of expanding the jump navigation</Button>
                        <Disclosure label="Bash: make web-e2e" />
                        <Disclosure label="Bash: failed command" error />
                        <Disclosure label="Details" detail="Uptime 2h" :open="true" />
                        <TranscriptEntry kind="thinking">
                            <Disclosure label="Thinking" :open="true">
                                <template #body><div class="thinking-body"><p>Considering the next step.</p></div></template>
                            </Disclosure>
                        </TranscriptEntry>
                        <ToolCall :call="sampleEdit" :details="sampleEditDetails" :result="null" />
                        <div class="reader-controls" role="group" aria-label="Compact reading example">
                            <IconButton icon="density-small" label="Compact transcript" aria-pressed="true" variant="tonal" />
                            <IconButton icon="settings" label="Settings" />
                        </div>
                        <ToolCall :call="sampleEdit" :details="sampleEditDetails" :result="null" compact />
                        <div class="reader-controls">
                            <Button compact variant="text">3 / 18</Button>
                            <Button narrow variant="text">33 / 180</Button>
                            <Button narrow truncate variant="text" aria-label="Open /repo/docs">docs</Button>
                            <IconButton compact icon="back" label="Previous page (compact)" />
                            <IconButton compact icon="forward" label="Next page (compact)" />
                            <IconButton compact icon="back" label="Previous page (compact, disabled)" disabled />
                        </div>
                    </div>

                    <div class="group">
                        <h3 class="group-title">File reader</h3>
                        <ContainerFileReader container="sample-reader" path="/work/repo/reader.py" :fetch-entry="sampleFile" />
                        <ContainerFileReader container="sample-reader" path="/work/repo/readme.md" :fetch-entry="sampleFile" />
                    </div>
                    <div class="group">
                        <h3 class="group-title">Commit review</h3>
                        <CommitReview :commit="COMMIT_SAMPLE" container="sample-reader" :fetch-diff="sampleDiff" />
                    </div>
                    <div class="group">
                        <h3 class="group-title">Pagination</h3>
                        <nav class="pagination-sample" aria-label="Earlier sessions example">
                            <IconButton icon="back" variant="tonal" label="Previous earlier sessions" disabled />
                            <span aria-live="polite">Page 1 of 3</span>
                            <IconButton icon="forward" variant="tonal" label="Next earlier sessions" />
                        </nav>
                    </div>

                    <div class="group">
                        <h3 class="group-title">Lock screen</h3>
                        <LockedView :sample="{state: 'locked', idle_seconds: 600, forced: false, device_name: 'Kitchen tablet'}" />
                        <LockedView :sample="{state: 'locked', idle_seconds: 600, forced: true, device_name: 'Kitchen tablet'}"
                            sample-error="Wrong PIN. 3 attempts left before this device is logged out." />
                    </div>

                    <div class="group">
                        <h3 class="group-title">Screen lock settings</h3>
                        <ScreenLockSettings :sample="{state: 'none', idle_seconds: null, forced: false, device_name: 'Kitchen tablet'}" />
                        <ScreenLockSettings :sample="{state: 'unlocked', idle_seconds: 600, forced: false, device_name: 'Kitchen tablet'}" />
                        <ScreenLockSettings :sample="{state: 'unlocked', idle_seconds: 1800, forced: false, device_name: 'Kitchen tablet'}"
                            sample-mode="change" sample-error="Wrong PIN. 4 attempts left before this device is logged out." />
                        <ScreenLockSettings :sample="{state: 'unlocked', idle_seconds: 600, forced: false, device_name: 'Kitchen tablet'}"
                            sample-mode="remove" />
                    </div>

                    <div class="group">
                        <h3 class="group-title">Shape scale</h3>
                        <ul class="shapes">
                            <li
                                v-for="shape in SHAPES"
                                :key="shape"
                                class="shape"
                                :style="{borderRadius: `var(--md-shape-${shape})`}"
                            >
                                {{ shape }}
                            </li>
                        </ul>
                    </div>
                    <div class="group">
                        <h3 class="group-title">Answer discard confirmation</h3>
                        <AnswerPanel :set="sampleQuestions" :available="true" />
                    </div>
                    <div class="group" data-group="command-progress">
                        <h3 class="group-title">Command progress</h3>
                        <ProgressGallery label="Pending" :entry="{entry_id: 0, argv: ['pr', 'push', 'sample'], display_command: 'jb pr push sample', target: 'sample', origin: 'web', state: 'running', finished: false}" />
                        <ProgressGallery label="Running" :entry="{entry_id: 1, argv: ['pr', 'push', 'sample'], display_command: 'jb pr push sample', target: 'sample', origin: 'web', state: 'running', finished: false, output: 'Pushing branch...'}" />
                        <ProgressGallery label="Succeeded" :entry="{entry_id: 2, argv: ['pr', 'push', 'sample'], display_command: 'jb pr push sample', target: 'sample', origin: 'web', state: 'done', finished: true, output: 'Published https://example.com/pull/42'}" />
                        <ProgressGallery label="Failed" :entry="{entry_id: 3, argv: ['pr', 'push', 'sample'], display_command: 'jb pr push sample', target: 'sample', origin: 'web', state: 'failed', finished: true, error: 'Push failed'}" />
                        <ProgressGallery label="Asking" :entry="{entry_id: 6, argv: ['git', 'retarget', 'dev-plan-3'], display_command: 'jb git retarget dev-plan-3', target: 'dev-plan-3', origin: 'web', state: 'awaiting', finished: false}" :prompt="{id: 1, kind: 'choose_one', question: 'New base branch for dev-plan-3?', options: [{id: 'dev-ork', title: 'dev-ork', label: 'dev-ork'}, {id: 'dev', title: 'dev', label: 'dev'}, {id: 'release', title: 'release/1.9', label: 'release/1.9'}], default: 'dev-ork'}" />
                        <ProgressGallery label="Bulk" :entry="{entry_id: 4, batch_id: 10, batch_members: ['sample', 'worker', 'review'], argv: ['git', 'pull', 'sample', 'worker', 'review'], display_command: 'jb git pull <container>', target: 'sample, worker, review', origin: 'web', state: 'running', finished: false, output: 'Sending commits to host…\nPulled sample\nPulling worker…', member_progress: {sample: {state: 'done', output: 'Pulled sample'}, worker: {state: 'running', output: 'Pulling worker…'}, review: {state: 'queued', output: ''}}}" />
                    </div>
                </section>
            </template>
            </template>
        </div>
    </main>
</template>

<style src="../styles/transcript-timeline.css"></style>
<style scoped>
.pending-sample { display: flex; align-items: center; gap: var(--md-space-16); padding: var(--md-space-16); }
.gallery-strips { position: relative; display: grid; grid-template-columns: minmax(0, 1fr); gap: var(--md-space-8); background: var(--md-panel-bg); }
.gallery-model-picker { position: absolute; }
.diagram-sample { height: calc(var(--md-space-32) * 3); overflow: hidden; }
.notification-rows-sample { margin: 0; padding: 0; list-style: none; }
.title-bar-sample { position: relative; overflow: clip; contain: paint; }
.breadcrumb-samples { display: flex; flex-wrap: wrap; gap: var(--md-space-8); }
.gallery {
    padding: var(--md-space-16);
}
.gallery-title {
    margin: 0 0 var(--md-space-16);
    font-size: var(--md-type-title-large-size);
    line-height: var(--md-type-title-large-line-height);
    font-weight: var(--md-type-title-large-weight);
}
.panels {
    display: grid;
    grid-template-columns: repeat(auto-fill, minmax(min(100%, 22rem), 1fr));
    gap: var(--md-space-16);
}
.panel {
    min-width: 0;
    padding: var(--md-space-16);
    background: var(--md-surface);
    color: var(--md-on-surface);
    border: 1px solid var(--md-outline-variant);
    border-radius: var(--md-shape-large);
    font-family: var(--md-font-body);
}
.panel-title {
    margin: 0 0 var(--md-space-12);
    font-size: var(--md-type-title-medium-size);
    line-height: var(--md-type-title-medium-line-height);
    font-weight: var(--md-type-title-medium-weight);
}
.group + .group {
    margin-top: var(--md-space-16);
}
.load-history-sample { max-width: var(--md-layout-details-width); background: var(--md-surface-container); border: 1px solid var(--md-outline-variant); border-radius: var(--md-shape-extra-small); }
.sample-title { margin: var(--md-space-8) 0; font-size: var(--md-type-label-large-size); line-height: var(--md-type-label-large-line-height); }
/* Keep the queued label on the gallery's whole-pixel grid. */
.reader-sample :deep(.queued-label) { line-height: var(--md-type-label-small-line-height); }
.scrollbar-sample {
    height: var(--md-scrollbar-sample-height);
    overflow: auto;
    background: var(--md-surface);
}
.group-title {
    margin: 0 0 var(--md-space-8);
    color: var(--md-on-surface-variant);
    font-size: var(--md-type-label-large-size);
    line-height: var(--md-type-label-large-line-height);
    font-weight: var(--md-type-label-large-weight);
}
.swatches,
.shapes {
    list-style: none;
    margin: 0;
    padding: 0;
    display: grid;
    gap: var(--md-space-8);
}
.swatch-item {
    display: flex;
    align-items: center;
    gap: var(--md-space-8);
    min-width: 0;
}
.swatch {
    flex: none;
    width: var(--md-target-min);
    height: var(--md-space-24);
    border: 1px solid var(--md-outline);
    border-radius: var(--md-shape-small);
}
.swatch-name {
    font-family: var(--md-font-mono);
    font-size: var(--md-type-body-small-size);
    line-height: var(--md-type-body-small-line-height);
    color: var(--md-on-surface-variant);
    overflow-wrap: anywhere;
}
.group > .entry {
    margin: var(--md-space-24) 0;
}
.reader-controls {
    display: flex;
    align-items: center;
    gap: var(--md-space-8);
    margin-top: var(--md-space-24);
}
.samples {
    display: flex;
    flex-wrap: wrap;
    align-items: center;
    gap: var(--md-space-8);
}
.agent-pill-samples > * { width: var(--md-container-card-agent); }
.samples + .samples {
    margin-top: var(--md-space-8);
}
.field-samples {
    display: grid;
    gap: var(--md-space-16);
}
.rows {
    list-style: none;
    margin: 0;
    padding: 0;
    display: grid;
    /* A card's preferred width must not grow the sample's track. */
    grid-template-columns: minmax(0, 1fr);
    gap: var(--md-space-4);
}
.sample-row { display: flex; flex-wrap: wrap; align-items: center; gap: var(--md-space-16); margin-block: var(--md-space-8); font-size: var(--md-container-card-count); }
.meter-sample { width: 7rem; }
.card-target-sample {
    display: grid;
    grid-template-columns: repeat(3, minmax(0, 1fr));
    grid-auto-rows: var(--md-target-min);
    border: 1px solid var(--md-hairline);
    border-radius: var(--md-shape-large);
    overflow: hidden;
    background: var(--md-surface-container-lowest);
}
.card-target-sample .card-target { justify-content: center; }
[data-group="container-card-fixed"] .rows {
    /* Round gallery tracks, not the cards, so subsequent groups stay pixel-aligned. */
    grid-auto-rows: round(up, calc(var(--md-container-card-header) + 2 * var(--md-container-card-data-row) + var(--md-container-card-footer) + 2 * var(--md-container-card-inset) + 2px), 1px);
}
@media (pointer: coarse) {
    [data-group="container-card-fixed"] .rows {
        grid-auto-rows: round(up, calc(4 * var(--md-container-card-touch-target) + 2 * var(--md-container-card-touch-inset) + 2px), 1px);
    }
}
.row-line {
    margin: var(--md-space-4) 0 0;
}
.row-cells {
    display: flex;
    flex-wrap: wrap;
    gap: var(--md-space-4) var(--md-space-16);
    margin: var(--md-space-4) 0 0;
}
.row-cells div {
    display: flex;
    gap: var(--md-space-4);
}
.row-cells dt {
    color: var(--md-on-surface-variant);
}
.row-cells dd {
    margin: 0;
}
.type-sample {
    margin: 0 0 var(--md-space-4);
}
.shapes {
    grid-template-columns: repeat(auto-fill, minmax(5rem, 1fr));
}
.shape {
    display: grid;
    place-items: center;
    min-height: var(--md-target-row);
    border: 1px solid var(--md-hairline);
    background: var(--md-primary-container);
    color: var(--md-on-primary-container);
    font-size: var(--md-type-label-medium-size);
    font-weight: var(--md-type-label-medium-weight);
    transition: background-color var(--md-motion-duration) var(--md-motion-easing);
}
.composer-floating-sample { position: relative; height: var(--md-target-row); }
.pagination-sample { display: flex; align-items: center; justify-content: center; gap: var(--md-space-16); }
.shape:hover {
    background: var(--md-surface-container-highest);
}
</style>
