import {onBeforeUnmount, ref, type Ref} from "vue"

/** Below this width the layout is the phone layout (the stylesheets' 600px breakpoint). */
export const PHONE_QUERY = "(width < 600px)"

/** True while the viewport is phone-sized; false where `matchMedia` is missing. */
export function usePhoneWidth(): Ref<boolean> {
    const phone = ref(false)
    if (typeof matchMedia === "undefined") return phone
    const query = matchMedia(PHONE_QUERY)
    phone.value = query.matches
    const update = (event: {matches: boolean}) => { phone.value = event.matches }
    query.addEventListener?.("change", update)
    onBeforeUnmount(() => query.removeEventListener?.("change", update))
    return phone
}
