<script setup lang="ts">
// Per-device display settings, kept in this browser, plus the name of this
// login session, which lives on the server (`GET/PUT /api/session`).
import {computed, onBeforeUnmount, onMounted, ref} from "vue"
import {notificationTypes} from '../browserNotifications'
import {enablePush, disablePush} from '../pushNotifications'
import {needsHomeScreenInstall} from '../iosPush'
import {useRouter} from "vue-router"
import {fetchSession, logout, renameSession} from "../api"
import {useDashboard} from "../dashboard"
import {sessionLock} from "../sessionLock"
import type {MetaMode, SyncVariant} from "../protocol"
import Button from "./ui/Button.vue"
import ScreenLockSettings from "./ScreenLockSettings.vue"
import NotificationSettingsTable from "./NotificationSettingsTable.vue"
import Field from "./ui/Field.vue"
import Select from "./ui/Select.vue"
import Switch from "./ui/Switch.vue"
import {
    CONTENT_WIDTH_RANGE,
    DIFF_PREVIEWS,
    type DiffPreview,
    READER_SPEEDS,
    type ReaderSpeed,
    FONT_SIZE_RANGE,
    INTERFACE_SCALES,
    type InterfaceScale,
    PAGE_STEPS,
    READER_CARD_OPACITY_RANGE,
    type PageStep,
    settings,
    availableThemes,
    THEME_LABELS,
    TOAST_DURATIONS,
    TOAST_DURATION_LABELS,
    type ToastDuration,
    updateSettings,
} from "../settings"
import {MENU_ORDERS, MENU_ORDER_LABELS, type MenuOrder} from "../menuOrder"
import {DETAILS_PANE_SIDES, DETAILS_PANE_SIDE_LABELS, type DetailsPaneSide} from "../detailsPaneSide"

const props = defineProps<{inDrawer?: boolean}>()
const dashboard = useDashboard()
const router = useRouter()
const logoutError = ref("")
const logoutPending = ref(false)
async function signOut() {
    if (logoutPending.value) return
    logoutPending.value = true
    logoutError.value = ""
    try {
        await logout()
        sessionLock.reset()
        dashboard?.stop()
        if (props.inDrawer) {
            const state = {...history.state}
            delete state.jailbeeSettings
            history.replaceState(state, "")
            await router.replace({name: "login"})
        } else {
            await router.push({name: "login"})
        }
    } catch {
        logoutError.value = "Could not log out. Please try again."
    } finally {
        logoutPending.value = false
    }
}
const secureNotifications = globalThis.isSecureContext === true
const supportsNotifications = typeof Notification !== 'undefined'
const homeScreenInstallHint = needsHomeScreenInstall()
const notificationPermissionError = ref('')
const permissionPending = ref(false)
const notificationControlsDisabled = computed(() => !secureNotifications || !supportsNotifications || !dashboard?.state.notificationSettings || dashboard.state.notificationSettingsPending || permissionPending.value)
async function enableBrowserNotifications(enabled: boolean) {
    if (notificationControlsDisabled.value || !dashboard?.state.notificationSettings) return
    notificationPermissionError.value = ''
    permissionPending.value = true
    try {
        if (enabled && Notification.permission !== 'granted' && await Notification.requestPermission() !== 'granted') {
            notificationPermissionError.value = 'Notification permission was not granted. Allow notifications in your browser site settings to enable them.'
            return
        }
        if (enabled) await enablePush()
        else await disablePush()
        await dashboard.saveNotificationSettings({...dashboard.state.notificationSettings, browser_enabled: enabled})
    } catch {
        notificationPermissionError.value = 'Notifications could not be enabled. Check browser permission and the connection, then try again.'
    } finally { permissionPending.value = false }
}
function toggleNotificationType(column: 'toast_types' | 'enabled_types', type: import('../protocol').UserNotificationType, enabled: boolean) {
    const prefs = dashboard?.state.notificationSettings
    if (!prefs || dashboard?.state.notificationSettingsPending || (column === 'enabled_types' && (notificationControlsDisabled.value || !prefs.browser_enabled))) return
    void dashboard?.saveNotificationSettings({...prefs, [column]: notificationTypes.filter(item => item.type === type ? enabled : prefs[column].includes(item.type)).map(item => item.type)})
}
const deviceName = ref("")
const deviceError = ref("")
const deviceSaved = ref(false)

// The last keydown, in memory only: lets a device's hardware buttons be checked.
const lastKey = ref<{key: string; code: string} | null>(null)
function recordKey(event: KeyboardEvent) {
    lastKey.value = {key: event.key, code: event.code}
}
onMounted(() => window.addEventListener("keydown", recordKey, true))
onBeforeUnmount(() => window.removeEventListener("keydown", recordKey, true))

onMounted(async () => {
    void dashboard?.loadNotificationSettings()
    try {
        deviceName.value = (await fetchSession()).device_name
    } catch {
        // the field stays empty; saving still works
    }
})

async function saveDeviceName() {
    deviceSaved.value = false
    const name = deviceName.value.trim()
    if (!name) {
        deviceError.value = "Give this session a name."
        return
    }
    try {
        const stored = await renameSession(name)
        deviceName.value = stored
        deviceError.value = ""
        deviceSaved.value = true
        if (dashboard) dashboard.state.device = stored
    } catch {
        deviceError.value = "The name could not be saved."
    }
}

function selected(where: "card" | "popup", name: string): boolean {
    const prefs = dashboard?.state.cardSettings
    if (!prefs) return false
    const chosen = prefs[where]
    return chosen === null ? (where === "popup" ? prefs.fields.find(f => f.name === name)?.popup_default !== false : !!prefs.fields.find(f => f.name === name)?.card_default) : chosen.includes(name)
}
function toggleField(where: "card" | "popup", name: string, checked: boolean) {
    const prefs = dashboard?.state.cardSettings
    if (!prefs) return
    const next = prefs.fields.filter(f => f.name === name ? checked : selected(where, f.name)).map(f => f.name)
    dashboard?.saveCardSettings(where === "card" ? next : prefs.card, where === "popup" ? next : prefs.popup, prefs.sync ?? null)
}

function number(event: Event): number {
    return Number((event.target as HTMLInputElement).value)
}
</script>

<template>
    <p v-if="dashboard?.state.actionsDisabled" role="note">Browser actions are read-only. Enable commands in remote.web.commands on the host to show action menus.</p>
    <div class="settings-panel" :class="{'settings-panel-drawer': props.inDrawer}">
        <p class="muted">Display choices below are kept on this device unless noted.</p>

        <fieldset>
            <legend>This session</legend>
            <form class="rename" @submit.prevent="saveDeviceName">
                <Field v-model="deviceName" label="Name shown in Settings and in jailbee remote web auth"
                    name="device" autocomplete="off" :maxlength="100" :error="deviceError" />
                <Button type="submit" variant="primary">Save name</Button>
            </form>
            <p v-if="deviceSaved" class="muted" role="status">Saved.</p>
            <p v-if="logoutError" role="alert">{{ logoutError }}</p>
            <Button :disabled="logoutPending" @click="signOut">Log out</Button>
        </fieldset>

        <ScreenLockSettings />

        <fieldset>
            <legend>Notifications</legend>
            <p class="muted">These choices are saved on the server for this login session.</p>
            <p v-if="!secureNotifications" role="note">Needs HTTPS or localhost. <a href="https://jailbee.gisgro.io/docs/web-dashboard/#behind-a-reverse-proxy" target="_blank" rel="noopener noreferrer">Set up HTTPS with a reverse proxy</a>.</p>
            <p v-else-if="!supportsNotifications" role="note">Browser notifications are not supported by this browser.</p>
            <p v-if="homeScreenInstallHint" role="note">On iPhone and iPad, push notifications need the installed app: tap Share, then Add to Home Screen to install JailBee to your home screen, and open it from there.</p>
            <p v-if="dashboard?.state.notificationSettingsError" role="alert">{{ dashboard.state.notificationSettingsError }}</p>
            <p v-if="notificationPermissionError" role="alert">{{ notificationPermissionError }}</p>
            <label class="switch-row">
                <span>Browser notifications</span>
                <Switch label="Browser notifications" :model-value="dashboard?.state.notificationSettings?.browser_enabled ?? false" :disabled="notificationControlsDisabled" @update:model-value="enableBrowserNotifications" />
            </label>
            <Select native label="Toast duration" aria-label="Toast duration" class="setting-field" :model-value="String(settings.toastDuration)"
                :options="TOAST_DURATIONS.map(value => ({value: String(value), label: TOAST_DURATION_LABELS[value]}))"
                @update:model-value="updateSettings({toastDuration: TOAST_DURATIONS.find(value => String(value) === $event) as ToastDuration})" />
            <p class="muted">Toast duration is saved on this device.</p>
            <NotificationSettingsTable v-if="dashboard?.state.notificationSettings" :settings="dashboard.state.notificationSettings"
                :disabled="dashboard.state.notificationSettingsPending" :desktop-disabled="notificationControlsDisabled || !dashboard.state.notificationSettings.browser_enabled"
                @change="toggleNotificationType" />
        </fieldset>

        <fieldset>
            <legend>Container cards</legend>
            <p class="muted">These choices are shared across devices. Panel choices apply to the inline details in the container view.</p>
            <p v-if="dashboard?.state.cardSettingsError" role="alert">{{ dashboard.state.cardSettingsError }}</p>
            <p v-if="!dashboard?.state.cardSettings" role="status">Card settings unavailable until connected.</p>
            <template v-else>
                <div class="card-fields"><strong>Field</strong><strong>Card</strong><strong>Panel</strong>
                    <template v-for="field in dashboard.state.cardSettings.fields" :key="field.name">
                        <span>{{ field.label }}</span>
                        <Switch :label="`${field.label} on Card`" :model-value="selected('card', field.name)" :disabled="field.card_available === false || !dashboard.state.connected || dashboard.state.cardSettingsPending" @update:model-value="toggleField('card', field.name, $event)" />
                        <Switch :label="`${field.label} in Panel`" :model-value="selected('popup', field.name)" :disabled="!dashboard.state.connected || dashboard.state.cardSettingsPending" @update:model-value="toggleField('popup', field.name, $event)" />
                    </template>
                </div>
                <Select native label="Sync slot" aria-label="Sync slot" class="setting-field" :model-value="dashboard.state.cardSettings.sync ?? 'target'"
                    :options="[{value: 'target', label: 'Sync target (host branch, orchestrator or PR head)'}, {value: 'host', label: 'Host branch ahead/behind'}]"
                    :disabled="!dashboard.state.connected || dashboard.state.cardSettingsPending"
                    @update:model-value="dashboard.saveCardSettings(dashboard.state.cardSettings.card, dashboard.state.cardSettings.popup, $event as SyncVariant)" />
                <Button data-reset-card-settings :disabled="!dashboard.state.connected || dashboard.state.cardSettingsPending" @click="dashboard.saveCardSettings(null, null)">Reset to defaults</Button>
            </template>
        </fieldset>

        <fieldset v-if="!settings.einkMode">
            <legend>Theme</legend>
            <label v-for="t in availableThemes('normal').filter(theme => theme !== 'eink')" :key="t" class="choice">
                <input
                    type="radio"
                    name="theme"
                    :value="t"
                    :checked="settings.theme === t"
                    @change="updateSettings({theme: t})"
                />
                {{ THEME_LABELS[t] }}
            </label>
        </fieldset>

        <fieldset>
            <legend>Display</legend>
            <Select native label="Reader motion" aria-label="Reader motion" class="setting-field" :model-value="settings.readerSpeed"
                :options="READER_SPEEDS.map(speed => ({value: speed, label: speed[0]!.toUpperCase() + speed.slice(1)}))"
                @update:model-value="updateSettings({readerSpeed: $event as ReaderSpeed})" />
            <label class="switch-row">
                <span>E-ink mode</span>
                <Switch label="E-ink mode" :model-value="settings.einkMode" @update:model-value="updateSettings({einkMode: $event})" />
            </label>
            <label class="switch-row">
                <span>Hide unavailable menu items</span>
                <Switch label="Hide unavailable menu items" :model-value="settings.hideUnavailableMenuItems"
                    @update:model-value="updateSettings({hideUnavailableMenuItems: $event})" />
            </label>
            <Select native label="Menu order" aria-label="Menu order" class="setting-field" :model-value="settings.menuOrder"
                :options="MENU_ORDERS.map(order => ({value: order, label: MENU_ORDER_LABELS[order]}))"
                @update:model-value="updateSettings({menuOrder: $event as MenuOrder})" />
            <p class="muted">Orders repositories and containers in the breadcrumb and logo menus.</p>
            <Select native label="Details pane" aria-label="Details pane" class="setting-field" :model-value="settings.detailsPaneSide"
                :options="DETAILS_PANE_SIDES.map(side => ({value: side, label: DETAILS_PANE_SIDE_LABELS[side]}))"
                @update:model-value="updateSettings({detailsPaneSide: $event as DetailsPaneSide})" />
            <p class="muted">Where the list view docks container details. Auto docks them on the right when the table fits beside them, otherwise under it; narrow windows use a drawer.</p>
            <label class="switch-row">
                <span>Follow new messages on e-ink</span>
                <Switch label="Follow new messages on e-ink" :model-value="settings.einkFollow"
                    @update:model-value="updateSettings({einkFollow: $event})" />
            </label>
        </fieldset>

        <fieldset v-if="settings.displayProfile === 'eink'">
            <legend>Page turns</legend>
            <Select native label="Page step" aria-label="Page step" class="setting-field" :model-value="String(settings.pageStep)"
                :options="PAGE_STEPS.map(step => ({value: String(step), label: `${step} %`}))"
                @update:model-value="updateSettings({pageStep: Number($event) as PageStep})" />
        </fieldset>

        <fieldset>
            <legend>Content width</legend>
            <label class="slider">Content width: {{ settings.contentWidth === 'full' ? 'Full width' : `${settings.contentWidth} characters` }}
                <input type="range" aria-label="Content width" :min="CONTENT_WIDTH_RANGE.min" :max="CONTENT_WIDTH_RANGE.max" :step="CONTENT_WIDTH_RANGE.step"
                    :value="settings.contentWidth === 'full' ? CONTENT_WIDTH_RANGE.max : settings.contentWidth"
                    @input="updateSettings({contentWidth: number($event) === CONTENT_WIDTH_RANGE.max ? 'full' : number($event)})" />
            </label>
            <p class="muted">Applies to prose in transcripts and files.</p>
            <label class="slider">Horizontal position: {{ settings.contentPosition }} %
                <input type="range" aria-label="Horizontal position" min="0" max="100" step="1"
                    :value="settings.contentPosition" :disabled="settings.contentWidth === 'full'"
                    @input="updateSettings({contentPosition: number($event)})" />
            </label>
            <p class="muted">Moves the transcript and composer without changing their width.</p>
        </fieldset>

        <fieldset>
            <legend>Interface scale</legend>
            <Select native label="Interface scale" aria-label="Interface scale" class="setting-field" :model-value="String(settings.interfaceScale)"
                :options="INTERFACE_SCALES.map(scale => ({value: String(scale), label: `${scale} %`}))"
                @update:model-value="updateSettings({interfaceScale: Number($event) as InterfaceScale})" />
        </fieldset>

        <fieldset>
            <legend>Text size</legend>
            <label class="slider">
                Body: {{ settings.bodyFontSize }}px
                <input
                    class="body-size"
                    type="range"
                    :min="FONT_SIZE_RANGE.min"
                    :max="FONT_SIZE_RANGE.max"
                    :value="settings.bodyFontSize"
                    @input="updateSettings({bodyFontSize: number($event)})"
                />
            </label>
            <label class="slider">
                Code: {{ settings.codeFontSize }}px
                <input
                    class="code-size"
                    type="range"
                    :min="FONT_SIZE_RANGE.min"
                    :max="FONT_SIZE_RANGE.max"
                    :value="settings.codeFontSize"
                    @input="updateSettings({codeFontSize: number($event)})"
                />
            </label>
            <p class="sample">The quick brown fox <code>jumps over()</code> the lazy dog.</p>
        </fieldset>

        <fieldset>
            <legend>Hardware keys</legend>
            <p data-key-diagnostic>
                <template v-if="lastKey">Last key, key: <code>{{ lastKey.key }}</code>, code: <code>{{ lastKey.code }}</code></template>
                <template v-else>Press a key to see what this device sends.</template>
            </p>
            <p class="muted">Shows the last key pressed; nothing is stored. Useful for checking a device's page-turn buttons.</p>
        </fieldset>

        <fieldset>
            <legend>Sessions</legend>
            <label class="switch-row">
                <span>Show only live sessions</span>
                <Switch label="Show only live sessions" :model-value="settings.liveSessionsOnly"
                    @update:model-value="updateSettings({liveSessionsOnly: $event})" />
            </label>
            <label class="switch-row">
                <span>Container card in conversations</span>
                <Switch label="Container card in conversations" :model-value="settings.sessionContainerCard"
                    @update:model-value="updateSettings({sessionContainerCard: $event})" />
            </label>
            <label class="slider">Container card opacity: {{ settings.readerCardOpacity }} %
                <input type="range" aria-label="Container card opacity" :min="READER_CARD_OPACITY_RANGE.min" :max="READER_CARD_OPACITY_RANGE.max"
                    :value="settings.readerCardOpacity" :disabled="!settings.sessionContainerCard || settings.displayProfile === 'eink'"
                    @input="updateSettings({readerCardOpacity: number($event)})" />
            </label>
            <p class="muted">Applies while the floating card is idle. E-ink keeps the card opaque.</p>
            <label class="switch-row">
                <span>Follow new messages (normal display)</span>
                <Switch label="Follow new messages (normal display)" :model-value="settings.followNewMessages"
                    @update:model-value="updateSettings({followNewMessages: $event})" />
            </label>
            <label class="switch-row">
                <span>Show thinking</span>
                <Switch label="Show thinking" :model-value="settings.showThinking"
                    @update:model-value="updateSettings({showThinking: $event})" />
            </label>
            <Select native label="Diff preview" class="setting-field" :model-value="String(settings.diffPreview)"
                :options="DIFF_PREVIEWS.map(value => ({value: String(value), label: value === 'collapsed' ? 'Collapsed' : value === 'all' ? 'All' : `${value} lines`}))"
                @update:model-value="updateSettings({diffPreview: DIFF_PREVIEWS.find(value => String(value) === $event) as DiffPreview})" />
            <label id="html-preview-scripts" class="switch-row">
                <span>Run scripts in HTML previews</span>
                <Switch label="Run scripts in HTML previews" :model-value="settings.runArtifactScripts"
                    @update:model-value="updateSettings({runArtifactScripts: $event})" />
            </label>
            <Select native label="Agent context" aria-label="Agent context" class="setting-field" :model-value="settings.agentContext"
                :options="[{value: 'hidden', label: 'Hidden'}, {value: 'collapsed', label: 'Collapsed'}, {value: 'shown', label: 'Shown'}]"
                @update:model-value="updateSettings({agentContext: $event as MetaMode})" />
            <p class="muted">
                Task notifications, system reminders and command output the agent writes into the
                transcript. Hidden sends none of it; Collapsed sends a label and loads the content when
                opened. Slash commands you typed always show as a line.
            </p>
        </fieldset>
    </div>
</template>

<style scoped>
.settings-panel {
    max-width: 36rem;
    margin: 0 auto;
    padding: var(--md-space-16);
}
.settings-panel-drawer { padding: 0; }
.muted {
    color: var(--md-on-surface-variant);
}
fieldset {
    min-width: 0;
    overflow-wrap: anywhere;
    margin: var(--md-space-16) 0;
    padding: var(--md-space-8) var(--md-space-16);
    border: 1px solid var(--md-outline-variant);
    border-radius: var(--md-shape-medium);
    background: var(--md-surface-container-low);
    color: var(--md-on-surface);
}
legend {
    padding: 0 var(--md-space-4);
    color: var(--md-on-surface-variant);
}
.card-fields {
    display: grid;
    grid-template-columns: minmax(0, 1fr) auto auto;
    align-items: center;
    gap: var(--md-space-8);
}
.choice,
.switch-row {
    display: flex;
    flex-wrap: wrap;
    align-items: center;
    justify-content: space-between;
    gap: var(--md-space-8);
    min-height: var(--md-target-min);
}
.choice {
    justify-content: flex-start;
}
.choice input, .slider input {
    accent-color: var(--md-primary);
}
.rename {
    display: flex;
    flex-direction: column;
    gap: var(--md-space-8);
}
.setting-field {
    margin: var(--md-space-8) 0;
}
.slider {
    display: flex;
    flex-direction: column;
    gap: var(--md-space-4);
    margin: var(--md-space-8) 0;
}
.slider input {
    width: 100%;
    min-height: var(--md-target-min);
}
.sample code {
    font-size: var(--font-size-code);
    font-family: var(--md-font-mono);
}
</style>
