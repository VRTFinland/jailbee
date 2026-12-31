import type {InjectionKey, Ref} from "vue"

/** Whether Tab stops at the `CardTarget`s below; a card in the grid says no until it has focus. */
export const CARD_TARGETS_TABBABLE: InjectionKey<Readonly<Ref<boolean>>> = Symbol("card-targets-tabbable")
