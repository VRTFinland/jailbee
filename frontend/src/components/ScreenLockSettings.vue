<script setup lang="ts">
// Settings → Screen lock (#206): a PIN for this device's session and an idle
// time. Hidden when the server runs without login. The PIN goes to the server
// and is dropped from the form at once; this browser never stores it.
import {computed, onBeforeUnmount, onMounted, ref} from "vue"
import {useRouter} from "vue-router"
import Button from "./ui/Button.vue"
import Field from "./ui/Field.vue"
import Icon from "./ui/Icon.vue"
import Select from "./ui/Select.vue"
import {clearToken, Unauthorized} from "../api"
import {
    DEFAULT_IDLE_SECONDS,
    IDLE_CHOICES,
    idleLabel,
    LockRevoked,
    type LockStatus,
    PIN_LOCKOUT_REASON,
    PIN_PATTERN,
    sessionLock,
    type UnlockResult,
} from "../sessionLock"

/**
 * `sample` shows a fixed status and asks the server nothing (the `/ui` gallery);
 * `sampleMode` opens the change form or the remove confirmation, `sampleError`
 * puts a current-PIN error on it.
 */
const props = defineProps<{sample?: LockStatus; sampleMode?: "change" | "remove"; sampleError?: string}>()
const router = useRouter()
const status = computed(() => props.sample ?? sessionLock.state.status)
const shown = computed(() => props.sample !== undefined || (sessionLock.state.available && status.value !== null))
const lockOn = computed(() => status.value !== null && status.value.state !== "none")

const pin = ref("")
const repeat = ref("")
const idle = ref(String(DEFAULT_IDLE_SECONDS))
const pinError = ref("")
const repeatError = ref("")
const actionError = ref("")
const busy = ref(false)
/** Which in-place form the on-state shows: the buttons, Change… or Remove lock…. */
const mode = ref<"buttons" | "change" | "remove">(props.sampleMode ?? "buttons")
const currentPin = ref("")
const currentError = ref(props.sampleError ?? "")
/** Whole seconds left of the server's wait between PIN guesses; 0 when none. */
const waitSeconds = ref(0)
let waitUntil = 0
let waitTimer: ReturnType<typeof setInterval> | undefined

const idleOptions = IDLE_CHOICES.map(seconds => ({value: String(seconds), label: idleLabel(seconds)}))

function tick() {
    waitSeconds.value = Math.max(0, Math.ceil((waitUntil - Date.now()) / 1000))
    if (waitSeconds.value === 0) stopWait()
}

function stopWait() {
    if (waitTimer !== undefined) clearInterval(waitTimer)
    waitTimer = undefined
}

function startWait(seconds: number) {
    stopWait()
    waitUntil = Date.now() + seconds * 1000
    tick()
    if (waitSeconds.value > 0) waitTimer = setInterval(tick, 250)
}

onBeforeUnmount(stopWait)

function openForm(next: "change" | "remove") {
    mode.value = next
    currentPin.value = ""
    pin.value = ""
    repeat.value = ""
    currentError.value = ""
    pinError.value = ""
    repeatError.value = ""
    actionError.value = ""
    idle.value = String(status.value?.idle_seconds ?? DEFAULT_IDLE_SECONDS)
}

function closeForm() {
    mode.value = "buttons"
    currentPin.value = ""
    pin.value = ""
    repeat.value = ""
    currentError.value = ""
    pinError.value = ""
    repeatError.value = ""
    stopWait()
    waitSeconds.value = 0
}

/** A wrong current PIN shows its message; a revoked session ends on the login view. */
async function settle(call: () => Promise<UnlockResult>): Promise<boolean> {
    busy.value = true
    let result: UnlockResult
    try {
        result = await call()
    } catch (e) {
        busy.value = false
        currentPin.value = ""
        if (e instanceof Unauthorized) {
            clearToken()
            sessionLock.reset()
            await router.replace({name: "login", query: e instanceof LockRevoked ? {reason: PIN_LOCKOUT_REASON} : {}})
            return false
        }
        throw e
    }
    busy.value = false
    currentPin.value = ""
    if (result.ok) return true
    currentError.value = result.error
    if (result.retryAfter > 0) startWait(result.retryAfter)
    return false
}

async function saveChange() {
    if (props.sample) return
    currentError.value = ""
    pinError.value = ""
    repeatError.value = ""
    if (!PIN_PATTERN.test(currentPin.value)) {
        currentError.value = "Enter the current PIN."
        return
    }
    const newPin = pin.value === "" ? undefined : pin.value
    if (newPin !== undefined && !PIN_PATTERN.test(newPin)) {
        pinError.value = "The PIN must be 4–12 digits."
        return
    }
    if (newPin !== undefined && newPin !== repeat.value) {
        repeatError.value = "The PINs do not match."
        return
    }
    const idleSeconds = Number(idle.value)
    const idleChanged = idleSeconds !== status.value?.idle_seconds
    if (newPin === undefined && !idleChanged) {
        pinError.value = "Enter a new PIN or choose another idle time."
        return
    }
    const done = await settle(() =>
        sessionLock.change(currentPin.value, {newPin, idleSeconds: idleChanged ? idleSeconds : undefined}),
    )
    pin.value = ""
    repeat.value = ""
    if (done) closeForm()
}

async function removeLock() {
    if (props.sample) return
    currentError.value = ""
    if (!PIN_PATTERN.test(currentPin.value)) {
        currentError.value = "Enter the current PIN."
        return
    }
    const done = await settle(() => sessionLock.remove(currentPin.value))
    if (done) closeForm()
}

onMounted(() => {
    if (props.sample) return
    void sessionLock.refresh().catch(() => undefined)
})

async function turnOn() {
    if (props.sample) return
    pinError.value = ""
    repeatError.value = ""
    actionError.value = ""
    if (!PIN_PATTERN.test(pin.value)) {
        pinError.value = "The PIN must be 4–12 digits."
        return
    }
    if (pin.value !== repeat.value) {
        repeatError.value = "The PINs do not match."
        return
    }
    busy.value = true
    const error = await sessionLock.configure(pin.value, Number(idle.value))
    busy.value = false
    pin.value = ""
    repeat.value = ""
    if (error) actionError.value = error
}

async function lockNow() {
    if (props.sample) return
    actionError.value = ""
    busy.value = true
    const error = await sessionLock.lockNow()
    busy.value = false
    if (error) actionError.value = error
}
</script>

<template>
    <fieldset v-if="shown" class="screen-lock">
        <legend>Screen lock</legend>
        <template v-if="lockOn && status">
            <p class="state-line" data-test="lock-state"><Icon name="lock" size="small" tone="primary" />On · locks after {{ idleLabel(status.idle_seconds) }}</p>
            <div v-if="mode === 'buttons'" class="buttons">
                <Button data-test="lock-now" variant="tonal" icon="lock" :disabled="busy" @click="lockNow">Lock now</Button>
                <Button data-test="lock-change" variant="text" @click="openForm('change')">Change…</Button>
                <Button data-test="lock-remove" variant="text" @click="openForm('remove')">Remove lock…</Button>
            </div>
            <form v-else-if="mode === 'change'" class="lock-form" data-test="lock-change-form" @submit.prevent="saveChange">
                <Field v-model="currentPin" label="Current PIN" name="lock-current-pin" type="password" inputmode="numeric" autocomplete="off"
                    pattern="[0-9]*" maxlength="12" :error="currentError || undefined" />
                <Field v-model="pin" label="New PIN" name="lock-pin" type="password" inputmode="numeric" autocomplete="off"
                    pattern="[0-9]*" maxlength="12" help="Leave empty to keep the current PIN" :error="pinError || undefined" />
                <Field v-model="repeat" label="Repeat new PIN" name="lock-pin-repeat" type="password" inputmode="numeric" autocomplete="off"
                    pattern="[0-9]*" maxlength="12" :error="repeatError || undefined" />
                <Select v-model="idle" native label="Lock after" aria-label="Lock after" name="lock-idle" :options="idleOptions" />
                <p v-if="waitSeconds > 0" class="muted" data-test="lock-wait">Try again in {{ waitSeconds }} s.</p>
                <div class="buttons end">
                    <Button data-test="lock-cancel" variant="text" :disabled="busy" @click="closeForm">Cancel</Button>
                    <Button data-test="lock-save" type="submit" variant="tonal" :disabled="busy || waitSeconds > 0">Save</Button>
                </div>
            </form>
            <form v-else class="lock-form" data-test="lock-remove-form" @submit.prevent="removeLock">
                <p>Remove the lock from this device? Anyone holding it can then use the dashboard until it is logged out.</p>
                <Field v-model="currentPin" label="Current PIN" name="lock-current-pin" type="password" inputmode="numeric" autocomplete="off"
                    pattern="[0-9]*" maxlength="12" :error="currentError || undefined" />
                <p v-if="waitSeconds > 0" class="muted" data-test="lock-wait">Try again in {{ waitSeconds }} s.</p>
                <div class="buttons end">
                    <Button data-test="lock-cancel" variant="text" :disabled="busy" @click="closeForm">Cancel</Button>
                    <Button data-test="lock-remove-confirm" type="submit" variant="danger" :disabled="busy || waitSeconds > 0">Remove lock</Button>
                </div>
            </form>
        </template>
        <form v-else class="lock-form" @submit.prevent="turnOn">
            <p class="muted">Asks for a PIN on this device after it has been idle. The server checks the PIN; this browser never stores it.</p>
            <Field v-model="pin" label="New PIN" name="lock-pin" type="password" inputmode="numeric" autocomplete="off"
                pattern="[0-9]*" maxlength="12" help="4–12 digits" :error="pinError || undefined" />
            <Field v-model="repeat" label="Repeat PIN" name="lock-pin-repeat" type="password" inputmode="numeric" autocomplete="off"
                pattern="[0-9]*" maxlength="12" :error="repeatError || undefined" />
            <Select v-model="idle" native label="Lock after" aria-label="Lock after" name="lock-idle" :options="idleOptions"
                help="1, 5, 10, 30 or 60 minutes" />
            <div class="buttons">
                <Button data-test="lock-on" type="submit" variant="tonal" icon="lock" :disabled="busy">Turn on lock</Button>
            </div>
        </form>
        <p v-if="actionError" role="alert" class="error">{{ actionError }}</p>
    </fieldset>
</template>

<style scoped>
/* Text buttons are underlined in e-ink, as links are. */
[data-theme="eink"] .button[data-variant="text"],
[data-profile="eink"] .button[data-variant="text"] {
    text-decoration: underline;
}
/* The Settings fieldset look, also when shown alone (the /ui gallery). */
.screen-lock {
    display: flex;
    flex-direction: column;
    gap: var(--md-space-12);
    min-width: 0;
    margin: var(--md-space-16) 0;
    padding: var(--md-space-8) var(--md-space-16) var(--md-space-16);
    border: 1px solid var(--md-outline-variant);
    border-radius: var(--md-shape-medium);
    background: var(--md-surface-container-low);
    color: var(--md-on-surface);
}
.screen-lock legend {
    padding: 0 var(--md-space-4);
    color: var(--md-on-surface-variant);
}
.lock-form {
    display: flex;
    flex-direction: column;
    gap: var(--md-space-12);
}
.muted {
    margin: 0;
    color: var(--md-on-surface-variant);
}
.state-line {
    display: flex;
    align-items: center;
    gap: var(--md-space-8);
    margin: 0;
    font-weight: var(--md-type-label-large-weight);
}
.buttons {
    display: flex;
    flex-wrap: wrap;
    align-items: center;
    gap: var(--md-space-8);
}
.buttons.end {
    justify-content: flex-end;
}
.lock-form p {
    margin: 0;
}
.error {
    margin: 0;
    color: var(--md-error);
}
</style>
