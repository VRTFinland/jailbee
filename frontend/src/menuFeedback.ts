import {ref} from "vue"

export const menuFeedback = ref("")
export const menuFeedbackLabel = ref("Unavailable action")
let timer: ReturnType<typeof setTimeout> | undefined

export function showUnavailable(reason: string | undefined): void {
    show(reason, 'Unavailable action')
}

export function showInfo(reason: string | undefined): void {
    show(reason, 'Action update')
}

function show(reason: string | undefined, label: string): void {
    if (!reason) return
    menuFeedbackLabel.value = label
    menuFeedback.value = reason
    clearTimeout(timer)
    timer = setTimeout(() => { menuFeedback.value = "" }, 6000)
}
