import {computed, inject, provide, type ComputedRef, type InjectionKey} from "vue"
import type {RouteLocationRaw} from "vue-router"
import type {ContainerCardData, ContainerRow} from "../../../protocol"

/** An editor that belongs to a part of the card and exists when the server's menu offers it. */
export type CardPart = "mounts" | "egress"

/**
 * What every region of one container card shares. The shell provides it; a
 * region reads facts from it and reports back through it, and never sizes
 * itself: its grid cell comes from the shell.
 */
export interface CardScope {
    row: ComputedRef<ContainerRow>
    /** Absent until the server has sent the container's readings. */
    card: ComputedRef<ContainerCardData | undefined>
    /** The repository prefix, which session links need. */
    prefix: ComputedRef<string | undefined>
    containerRoute: ComputedRef<RouteLocationRaw>
    /** Work in progress in words ("Creating · cloning"), empty when there is none. */
    workLabel: ComputedRef<string>
    /** Whether the server's menu offers the part's editor now. */
    partAvailable: (part: CardPart) => boolean
    openPart: (part: CardPart) => void
    /** Tell the owner that the card led somewhere, so an enclosing popover closes. */
    navigated: () => void
}

const CARD: InjectionKey<CardScope> = Symbol("container-card")

export function provideCard(row: () => ContainerRow, scope: Omit<CardScope, "row" | "card">): CardScope {
    const value: CardScope = {...scope, row: computed(row), card: computed(() => row().card)}
    provide(CARD, value)
    return value
}

export function useCard(): CardScope {
    const value = inject(CARD)
    if (!value) throw new Error("A card region needs a ContainerCard around it")
    return value
}

/** The lines of a hint, without the empty ones. */
export function lines(...parts: (string | false | null | undefined)[]): string | undefined {
    return parts.filter(Boolean).join("\n") || undefined
}
