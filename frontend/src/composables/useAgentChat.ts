import {computed, ref} from "vue"
import {ApiError, Locked, Unauthorized} from "../api"
import type {MessageOutcome, RenderedEntry} from "../protocol"
import {trackUnsentWork} from "../reloadDrafts"

const WAIT_MS = 30000
// Claude's terminal editor expands pasted tabs before writing the user turn.
const normalize = (text: string) => text.replace(/[\x00-\x08\x0b-\x1f\x7f-\x9f]/g, "").replace(/\t/g, "    ").trim()

/** What a failed request says about the message. Without an answer from the server itself, it may have been sent. */
function sendFailure(cause: unknown): string {
    if (cause instanceof ApiError) {
        if (cause.detail) return cause.detail
        if (cause.status === 413) return "The message is larger than the server or its proxy accepts."
        if (cause.status < 500) return "The message could not be sent."
    }
    if (cause instanceof Unauthorized || cause instanceof Locked) return "The message could not be sent."
    return "The server did not confirm the message. Check the conversation before sending it again."
}

/** One send gate shared by the composer and other session input surfaces. */
export function useAgentChat(available: () => boolean, deliver: (text: string) => Promise<MessageOutcome>) {
    const draft = ref("")
    const sending = ref(false)
    /** Set by the draft store (useMessageDraft): a draft the server or, offline, browser storage holds survives a reload and does not hold one. */
    const draftSaved = ref(false)
    trackUnsentWork(computed(() => (draft.value.length > 0 && !draftSaved.value) || sending.value))
    const awaiting = ref(false)
    const error = ref("")
    const status = ref("")
    let expected: string | null = null
    let matched = false
    let generation = 0
    let timer: ReturnType<typeof setTimeout> | undefined
    const busy = computed(() => sending.value || awaiting.value)
    function reset({sessionChanged = false}: {sessionChanged?: boolean} = {}) {
        // Reloads lose echo continuity, not the result of an already submitted POST.
        if (sessionChanged) generation++
        if (timer !== undefined) clearTimeout(timer)
        timer = undefined
        if (sessionChanged) sending.value = false
        awaiting.value = false
        expected = null
        matched = false
        status.value = ""
        error.value = ""
    }
    function finish(confirmed = true) {
        if (timer !== undefined) clearTimeout(timer)
        timer = undefined
        awaiting.value = false
        expected = null
        status.value = confirmed ? "Delivered" : "Pasted; transcript confirmation unavailable"
    }
    function observe(entries: RenderedEntry[]) {
        if (expected === null || !entries.some(entry => entry.kind === "user" && !entry.meta &&
            typeof entry.text === "string" && normalize(entry.text) === expected)) return
        matched = true
        if (!sending.value) finish()
    }
    async function send(text: string, hasAttachment = false): Promise<boolean> {
        if (busy.value || !available() || (!text.trim() && !hasAttachment)) return false
        const current = generation
        sending.value = true
        error.value = ""
        status.value = ""
        expected = hasAttachment ? null : normalize(text)
        matched = false
        try {
            const result = await deliver(text)
            if (current !== generation) return false
            if (result.code !== "delivered") {
                expected = null
                error.value = result.message
                return false
            }
            if (draft.value === text) draft.value = ""
            if (expected === null) finish(false)
            else if (matched) finish()
            else {
                awaiting.value = true
                status.value = "Waiting for transcript"
                timer = setTimeout(() => finish(false), WAIT_MS)
            }
            return true
        } catch (cause) {
            if (current === generation) {
                expected = null
                error.value = sendFailure(cause)
            }
            return false
        } finally {
            if (current === generation) sending.value = false
        }
    }
    return {draft, draftSaved, sending, awaiting, busy, error, status, send, observe, reset}
}
