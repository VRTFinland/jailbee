<script setup lang="ts">
// Settings → Screen lock (#206): a PIN for this device's session and an idle
// time. Hidden when the server runs without login. The PIN goes to the server
// and is dropped from the form at once; this browser never stores it.
import {computed, onMounted, ref} from "vue"
import Button from "./ui/Button.vue"
import Field from "./ui/Field.vue"
import Icon from "./ui/Icon.vue"
import Select from "./ui/Select.vue"
import {DEFAULT_IDLE_SECONDS, IDLE_CHOICES, idleLabel, type LockStatus, PIN_PATTERN, sessionLock} from "../sessionLock"

/** `sample` shows a fixed status and asks the server nothing (the `/ui` gallery). */
const props = defineProps<{sample?: LockStatus}>()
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

const idleOptions = IDLE_CHOICES.map(seconds => ({value: String(seconds), label: idleLabel(seconds)}))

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
            <div class="buttons">
                <Button data-test="lock-now" variant="tonal" icon="lock" :disabled="busy" @click="lockNow">Lock now</Button>
            </div>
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
.error {
    margin: 0;
    color: var(--md-error);
}
</style>
