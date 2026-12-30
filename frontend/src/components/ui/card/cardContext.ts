import {computed, inject, provide, type ComputedRef, type InjectionKey, type Ref} from "vue"
import type {RouteLocationRaw} from "vue-router"
import type {CardSession, ContainerCardData, ContainerRow, QuickAction, QuickKey} from "../../../protocol"
import {isBlockedRun} from "../../../blockedRuns"
import type {MenuItem} from "../menuTree"
import type {CardDestination} from "./cardSessions"

/**
 * What every region of one container card shares. The shell provides it; a
 * region reads facts from it and reports back through it, and never sizes
 * itself: its grid cell comes from the shell.
 */
export interface CardContextValue {
    row: ComputedRef<ContainerRow>
    /** Absent until the server has sent the container's readings. */
    card: ComputedRef<ContainerCardData | undefined>
    /** The repository prefix, which session links need. */
    prefix: ComputedRef<string | undefined>
    containerRoute: ComputedRef<RouteLocationRaw>
    /** Work in progress in words ("Creating · cloning"), empty when there is none. */
    workLabel: ComputedRef<string>
    /** The live sessions, most urgent first over all agents. */
    sessions: ComputedRef<CardSession[]>
    /** Where the card's surface leads, and its agent pill with it. */
    destination: ComputedRef<CardDestination>
    chooserOpen: Ref<boolean>
    /** The agent pill's element: the chooser opens from it and returns focus to it. */
    agentPill: Ref<HTMLElement | undefined>
    /** The server's direct action for a part of the card; absent when it does not apply. */
    quick: (key: QuickKey) => QuickAction | undefined
    /** Run or open that action. Nothing happens when the server has withdrawn it. */
    openQuick: (key: QuickKey) => void
    /** Tell the owner that the card led somewhere, so an enclosing popover closes. */
    navigated: () => void
}

const CARD: InjectionKey<CardContextValue> = Symbol("container-card")

export function provideCard(row: () => ContainerRow, scope: Omit<CardContextValue, "row" | "card">): CardContextValue {
    const value: CardContextValue = {...scope, row: computed(row), card: computed(() => row().card)}
    provide(CARD, value)
    return value
}

export function useCard(): CardContextValue {
    const value = inject(CARD)
    if (!value) throw new Error("A card region needs a ContainerCard around it")
    return value
}

/** What `CardTarget` needs to offer `item`: a refused action keeps its place and says why. */
export function quickTarget(item: QuickAction | undefined, does?: string): {action?: boolean; disabled?: boolean; hint?: string} {
    if (!item) return {}
    return item.disabled ? {action: true, disabled: true, hint: item.reason || "Unavailable"} : {action: true, hint: does ?? item.label}
}

/**
 * How a quick menu says that `item` is closed. A refusal of its own is written
 * in the row; while the state is not current every run closes at once, so there
 * the reason stays a hint and no row grows under the pointer.
 */
export function menuRefusal(item: QuickAction): Pick<MenuItem, "disabled" | "description" | "hint"> {
    if (!item.disabled) return {}
    const reason = item.reason || "Unavailable"
    return isBlockedRun(item) ? {disabled: true, hint: reason} : {disabled: true, description: reason}
}

/** The lines of a hint, without the empty ones. */
export function lines(...parts: (string | false | null | undefined)[]): string | undefined {
    return parts.filter(Boolean).join("\n") || undefined
}
