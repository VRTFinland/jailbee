<script setup lang="ts">
import {computed, onBeforeUnmount, onMounted, ref, useId} from 'vue'
import {ApiError, apiFetch} from '../api'
import {useDashboard} from '../dashboard'
import Button from './ui/Button.vue'
import Dialog from './ui/Dialog.vue'
import Field from './ui/Field.vue'
import StaleNotice from './ui/StaleNotice.vue'

const props = defineProps<{prefix: string}>()
const emit = defineEmits<{close: []}>()
const dashboard = useDashboard()
const branch = ref(''), base = ref(''), branches = ref<string[]>([])
const ready = ref(false), pending = ref(false), error = ref('')
const controller = new AbortController()
const url = `/api/repos/${encodeURIComponent(props.prefix)}/new-container`
const listId = useId()
const formId = useId()

onMounted(async () => {
    try {
        const choices = await apiFetch<{default_branch: string; branches: string[]}>(url, {signal: controller.signal})
        base.value = choices.default_branch
        branches.value = choices.branches
        ready.value = true
    } catch (reason) {
        if (!controller.signal.aborted) error.value = message(reason)
    }
})
onBeforeUnmount(() => controller.abort())

const canSubmit = computed(() => ready.value && !pending.value && !dashboard?.mutationsBlocked && !!branch.value.trim() && !!base.value.trim())
function message(reason: unknown): string {
    if (reason instanceof ApiError && reason.detail) return reason.detail
    return reason instanceof Error ? reason.message : String(reason)
}

async function submit() {
    if (!canSubmit.value) return
    pending.value = true
    error.value = ''
    const started = Date.now()
    try {
        const reply = await apiFetch<{entry_id: number; initiated: boolean}>(url, {
            method: 'POST', signal: controller.signal,
            body: JSON.stringify({branch: branch.value.trim(), base: base.value.trim()}),
        })
        if (controller.signal.aborted) return
        if (reply.initiated) dashboard?.trackCreation(reply.entry_id, started)
        emit('close')
    } catch (reason) {
        if (controller.signal.aborted) return
        pending.value = false
        error.value = message(reason)
    }
}
</script>

<template>
    <Dialog open title="New container" data-action-surface="new-container" :description="`Repository: ${prefix}`"
        close-label="Close New container" @update:open="open => { if (!open && !pending) emit('close') }">
        <form :id="formId" class="new-container-form" @submit.prevent="submit">
            <Field v-model="branch" label="New branch" required :disabled="pending" autocomplete="off" autocapitalize="none" :spellcheck="false" maxlength="1024" />
            <Field v-model="base" label="Base branch" required :disabled="pending || !ready" :list="listId" autocomplete="off" autocapitalize="none" :spellcheck="false" maxlength="1024" />
            <datalist :id="listId">
                <option v-for="name in branches" :key="name" :value="name" />
            </datalist>
            <p v-if="!ready && !error" role="status">Loading branches…</p>
            <p v-if="pending" role="status">Starting creation…</p>
            <div v-if="error" role="alert" class="new-container-error">
                {{ error }}
            </div>
            <StaleNotice v-if="dashboard?.staleReason" role="status" :reason="dashboard.staleReason" />
        </form>
        <template #actions>
            <Button :disabled="pending" @click="emit('close')">Cancel</Button>
            <Button variant="primary" type="submit" :form="formId" :disabled="!canSubmit">Create</Button>
        </template>
    </Dialog>
</template>

<style scoped>
.new-container-form { display: grid; gap: var(--md-space-12); min-width: 0; }
.new-container-error { color: var(--md-error); overflow-wrap: anywhere; }
</style>
