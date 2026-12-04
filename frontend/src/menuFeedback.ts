import {ref} from "vue"

export const menuFeedback = ref("")
let timer: ReturnType<typeof setTimeout> | undefined

export function showUnavailable(reason: string | undefined): void {
    if (!reason || !window.matchMedia?.("(pointer: coarse)").matches) return
    menuFeedback.value = reason
    clearTimeout(timer)
    timer = setTimeout(() => { menuFeedback.value = "" }, 6000)
}
