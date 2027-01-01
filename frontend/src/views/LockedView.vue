<script setup lang="ts">
// The screen lock (#206): the login page's column, nothing from the dashboard
// behind it. The PIN field is masked and asks for the OS number pad.
import {computed, onBeforeUnmount, onMounted, ref} from "vue"
import {useRouter} from "vue-router"
import Button from "../components/ui/Button.vue"
import Field from "../components/ui/Field.vue"
import Icon from "../components/ui/Icon.vue"
import {clearToken, logout, Unauthorized} from "../api"
import {idleLabel, LockRevoked, type LockStatus, PIN_LOCKOUT_REASON, PIN_PATTERN, sessionLock} from "../sessionLock"

/** `sample` shows a fixed status and asks the server nothing (the `/ui` gallery). */
const props = defineProps<{sample?: LockStatus; sampleError?: string}>()
const router = useRouter()
const pin = ref("")
const error = ref(props.sampleError ?? "")
const busy = ref(false)
/** Whole seconds left of the server's wait between guesses; 0 when none. */
const waitSeconds = ref(0)
let waitUntil = 0
let waitTimer: ReturnType<typeof setInterval> | undefined
const ready = computed(() => PIN_PATTERN.test(pin.value) && waitSeconds.value === 0)
const status = computed(() => props.sample ?? sessionLock.state.status)
const subtitle = computed(() => {
    const s = status.value
    if (!s) return ""
    return s.forced || s.idle_seconds === null ? s.device_name : `${s.device_name} · locked after ${idleLabel(s.idle_seconds)}`
})

async function toLogin(reason?: string) {
    sessionLock.reset()
    await router.replace(reason ? {name: "login", query: {reason}} : {name: "login"})
}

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

onMounted(async () => {
    if (props.sample) return
    // An unlock heard of meanwhile, here or through the socket, has led back to
    // where the tab was (`bindSessionLock`): do not lead away from there (#289).
    let left = false
    const off = sessionLock.onUnlocked(() => { left = true })
    try {
        await sessionLock.refresh()
    } catch (e) {
        if (e instanceof Unauthorized) {
            clearToken()
            await toLogin()
            return
        }
    } finally {
        off()
    }
    if (left) return
    const state = sessionLock.state.status?.state
    if (!sessionLock.state.available || state === "none" || state === "unlocked") {
        await router.replace(sessionLock.returnTo ?? "/")
        sessionLock.returnTo = null
    }
})

async function submit() {
    if (!ready.value || busy.value || props.sample) return
    busy.value = true
    error.value = ""
    try {
        const result = await sessionLock.unlock(pin.value)
        pin.value = ""
        if (!result.ok) {
            error.value = result.error
            if (result.retryAfter > 0) startWait(result.retryAfter)
        }
    } catch (e) {
        if (e instanceof Unauthorized) {
            clearToken()
            await toLogin(e instanceof LockRevoked ? PIN_LOCKOUT_REASON : undefined)
        }
    } finally {
        busy.value = false
    }
}

async function signOut() {
    if (props.sample) return
    try {
        await logout()
    } catch {
        // A gone session is logged out already; any other failure still leaves the lock screen.
        clearToken()
    }
    await toLogin()
}
</script>

<template>
    <main class="lock">
        <div class="lock-head">
            <Icon name="lock" size="large" tone="primary" />
            <h1>JailBee is locked</h1>
            <p v-if="subtitle" class="device" data-test="lock-device">{{ subtitle }}</p>
        </div>
        <form class="form" @submit.prevent="submit">
            <Field
                v-model="pin"
                label="PIN"
                name="pin"
                type="password"
                inputmode="numeric"
                autocomplete="off"
                pattern="[0-9]*"
                maxlength="12"
                :error="error || undefined"
                :autofocus="!sample"
            />
            <Button type="submit" variant="primary" :disabled="!ready || busy">
                {{ waitSeconds > 0 ? `Try again in ${waitSeconds} s` : "Unlock" }}
            </Button>
        </form>
        <Button class="logout" variant="text" icon="logout" data-test="lock-logout" @click="signOut">Log out</Button>
    </main>
</template>

<style scoped>
.lock {
    display: flex;
    flex-direction: column;
    gap: var(--md-space-16);
    max-width: 22rem;
    margin: 0 auto;
    padding: calc(var(--md-space-32) + var(--md-space-32)) var(--md-space-16);
}
.lock-head {
    display: flex;
    flex-direction: column;
    align-items: flex-start;
    gap: var(--md-space-8);
}
.lock-head h1 {
    margin: 0;
    font-size: var(--md-type-title-large-size);
    line-height: var(--md-type-title-large-line-height);
    font-weight: var(--md-type-title-large-weight);
}
.device {
    margin: 0;
    color: var(--md-on-surface-variant);
    font-size: var(--md-type-body-medium-size);
    line-height: var(--md-type-body-medium-line-height);
}
.form {
    display: flex;
    flex-direction: column;
    gap: var(--md-space-16);
}
.logout {
    align-self: flex-start;
}
/* The text button is underlined in e-ink, as links are. */
[data-theme="eink"] .logout,
[data-profile="eink"] .logout {
    text-decoration: underline;
}
</style>
