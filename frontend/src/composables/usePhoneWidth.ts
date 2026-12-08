import {onBeforeUnmount, ref, type Ref} from "vue"

/** Below this width the layout is the phone layout (the stylesheets' 600px breakpoint). */
export const PHONE_QUERY = "(width < 600px)"

/** True while the viewport is phone-sized; false where `matchMedia` is missing. */
export function usePhoneWidth(): Ref<boolean> {
    return useMediaQuery(PHONE_QUERY)
}

export function useMediaQuery(media: string): Ref<boolean> {
    const matches = ref(false)
    if (typeof matchMedia === "undefined") return matches
    const query = matchMedia(media)
    matches.value = query.matches
    const update = (event: {matches: boolean}) => { matches.value = event.matches }
    query.addEventListener?.("change", update)
    onBeforeUnmount(() => query.removeEventListener?.("change", update))
    return matches
}
