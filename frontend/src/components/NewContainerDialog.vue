<script setup lang="ts">
import {computed, onBeforeUnmount, onMounted, ref, useId, watch} from 'vue'
import {ApiError, apiFetch} from '../api'
import {useDashboard} from '../dashboard'
import Button from './ui/Button.vue'
import CommandOutput from './ui/CommandOutput.vue'
import Dialog from './ui/Dialog.vue'
import Field from './ui/Field.vue'

const props = defineProps<{prefix: string}>()
const emit = defineEmits<{close: []}>()
const dashboard = useDashboard()
const branch = ref(''), base = ref(''), branches = ref<string[]>([])
const ready = ref(false), pending = ref(false), error = ref(''), output = ref('')
const entryId = ref<number>()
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

const canSubmit = computed(() => ready.value && !pending.value && !!branch.value.trim() && !!base.value.trim())
function message(reason: unknown): string {
    if (reason instanceof ApiError && reason.detail) return reason.detail
    return reason instanceof Error ? reason.message : String(reason)
}

async function submit() {
    if (!canSubmit.value) return
    pending.value = true
    error.value = output.value = ''
    try {
        const reply = await apiFetch<{entry_id: number}>(url, {
            method: 'POST', signal: controller.signal,
            body: JSON.stringify({branch: branch.value.trim(), base: base.value.trim()}),
        })
        entryId.value = reply.entry_id
    } catch (reason) {
        if (controller.signal.aborted) return
        pending.value = false
        error.value = message(reason)
    }
}

// The runner can ask its normal follow-up questions before detaching the worker.
// Let the existing question dialog take focus while keeping both fields mounted.
const question = computed(() => dashboard?.state.commandQuestions.find(q => q.entry_id === entryId.value))
const answeringHere = computed(() => !!question.value && dashboard?.state.activeQuestion?.entry_id === entryId.value)
let lastQuestion: number | undefined
watch(question, value => {
    if (value && value.question_id !== lastQuestion && !dashboard?.state.activeQuestion) {
        lastQuestion = value.question_id
        dashboard?.openQuestion(value, {guarded: true})
    }
})
const entry = computed(() => dashboard?.state.actionEntries.find(row => row.entry_id === entryId.value))
watch(entry, value => {
    if (!value?.finished) return
    if (value.state === 'done') {
        emit('close')
        return
    }
    error.value = value.refused || value.error || (value.cancelled ? 'Creation cancelled.' : 'Could not start creation.')
    output.value = value.output ?? ''
    entryId.value = lastQuestion = undefined
    pending.value = false
})
</script>

<template>
    <Dialog :open="!answeringHere" title="New container" :description="`Repository: ${prefix}`"
        close-label="Close New container" @update:open="open => { if (!open) emit('close') }">
        <form :id="formId" class="new-container-form" @submit.prevent="submit">
            <Field v-model="branch" label="New branch" required :disabled="pending" autocomplete="off" autocapitalize="none" :spellcheck="false" maxlength="1024" />
            <Field v-model="base" label="Base branch" required :disabled="pending || !ready" :list="listId" autocomplete="off" autocapitalize="none" :spellcheck="false" maxlength="1024" />
            <datalist :id="listId">
                <option v-for="name in branches" :key="name" :value="name" />
            </datalist>
            <p v-if="!ready && !error" role="status">Loading branches…</p>
            <p v-if="pending" role="status">{{ question ? 'Awaiting an answer in Notifications.' : 'Starting creation…' }}</p>
            <div v-if="error" role="alert" class="new-container-error">
                {{ error }}
                <CommandOutput v-if="output" :text="output" collapsed />
            </div>
        </form>
        <template #actions>
            <Button @click="emit('close')">{{ pending ? 'Continue in background' : 'Cancel' }}</Button>
            <Button variant="primary" type="submit" :form="formId" :disabled="!canSubmit">Create</Button>
        </template>
    </Dialog>
</template>

<style scoped>
.new-container-form { display: grid; gap: var(--md-space-12); min-width: 0; }
.new-container-error { color: var(--md-error); overflow-wrap: anywhere; }
</style>
