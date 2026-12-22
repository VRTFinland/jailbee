// Per-device display preferences: one reactive object, kept in browser
// storage and applied to the document root. Storage access is wrapped by
// ./storage, so with storage blocked the app runs on defaults and keeps
// choices in memory for the session.
//
// To add a setting: extend `Settings`,
// give it a key, a default and a parser in `FIELDS`.
import {reactive, ref, watch} from "vue"
import type {ContainerFilter, MetaMode} from "./protocol"
import {readItem, writeItem} from "./storage"
import {MENU_ORDERS, type MenuOrder} from "./menuOrder"
import {
    DETAILS_PANE_SIDES, MAX_PANE_WIDTH, MIN_PANE_HEIGHT, MIN_PANE_WIDTH, type DetailsPaneSide,
} from "./detailsPaneSide"

export type Theme = "auto" | "light" | "dark" | "eink"
export const THEMES: readonly Theme[] = ["auto", "light", "dark", "eink"]
export const THEME_LABELS: Record<Theme, string> = {auto: "Auto", light: "Light", dark: "Dark", eink: "E-ink"}
export type ContainerLayout = "cards" | "list"
/** How the UI behaves: "eink" pages instead of scrolling and never animates. */
export type DisplayProfile = "normal" | "eink"
export const DISPLAY_PROFILES: readonly DisplayProfile[] = ["normal", "eink"]
/** Agent context: what transcripts show of the agent's own wrapper records. */
export const AGENT_CONTEXT_MODES: readonly MetaMode[] = ["hidden", "collapsed", "shown"]
export const INTERFACE_SCALES = [80, 90, 100, 110, 120] as const
export type InterfaceScale = (typeof INTERFACE_SCALES)[number]
export const FONT_SIZE_RANGE = {min: 12, max: 28} as const
export const READER_CARD_OPACITY_RANGE = {min: 30, max: 100} as const
export const PAGE_STEPS = [100, 90, 75, 66, 50] as const
export type PageStep = (typeof PAGE_STEPS)[number]

/** Character widths from 50 to 120; the slider endpoint removes the cap. */
export type ContentWidth = number | "full"
export const CONTENT_WIDTH_RANGE = {min: 50, max: 125, step: 5} as const
const LEGACY_WIDTHS: Record<string, ContentWidth> = {narrow: 80, medium: 105, wide: 120, full: "full"}

/** How long a toast stays: seconds, or open until the user closes it. */
export type ToastDuration = 5 | 10 | 20 | "until-dismissed"
export const TOAST_DURATIONS: readonly ToastDuration[] = [5, 10, 20, "until-dismissed"]
export const TOAST_DURATION_LABELS: Record<ToastDuration, string> = {5: "5 s", 10: "10 s", 20: "20 s", "until-dismissed": "Until dismissed"}
/** A Toast duration setting as the `Toast` primitive's `duration`: milliseconds, Infinity until dismissed. */
export function toastDurationMs(value: ToastDuration): number {
    return value === "until-dismissed" ? Infinity : value * 1000
}

export const READER_SPEEDS = ['off', 'fast', 'normal', 'slow'] as const
export type ReaderSpeed = (typeof READER_SPEEDS)[number]

export const DIFF_PREVIEWS = ["collapsed", 5, 10, 15, 20, 40, "all"] as const
export type DiffPreview = (typeof DIFF_PREVIEWS)[number]

export interface Settings {
    diffPreview: DiffPreview
    readerSpeed: ReaderSpeed
    toastDuration: ToastDuration
    contentWidth: ContentWidth
    contentPosition: number
    einkMode: boolean
    previousTheme: Theme
    theme: Theme
    displayProfile: DisplayProfile
    pageStep: PageStep
    interfaceScale: InterfaceScale
    bodyFontSize: number
    codeFontSize: number
    showThinking: boolean
    compactTranscript: boolean
    runArtifactScripts: boolean
    einkFollow: boolean
    followNewMessages: boolean
    agentContext: MetaMode
    containerFilter: ContainerFilter
    containerLayout: ContainerLayout | null
    detailsPaneOpen: boolean
    detailsPaneWidth: number
    /** Where the list view docks the details: right, under the table, or chosen by the window. */
    detailsPaneSide: DetailsPaneSide
    /** The bottom pane's chosen height; null for 40% of the workspace. */
    detailsPaneHeight: number | null
    liveSessionsOnly: boolean
    /** Show the session's floating container card in the transcript reader. */
    sessionContainerCard: boolean
    readerCardOpacity: number
    hideUnavailableMenuItems: boolean
    /** The order of repositories and containers in the breadcrumb and logo menus. */
    menuOrder: MenuOrder
}

interface Field<K extends keyof Settings> {
    key: string
    /** The stored string to a valid value, or undefined for garbage/absent. */
    parse: (raw: string | null) => Settings[K] | undefined
    serialize: (value: Settings[K]) => string
    fallback: () => Settings[K]
}

function clampSize(value: number): number {
    return Math.min(FONT_SIZE_RANGE.max, Math.max(FONT_SIZE_RANGE.min, Math.round(value)))
}

function sizeField<K extends "bodyFontSize" | "codeFontSize">(key: string, fallback: number): Field<K> {
    return {
        key,
        parse: (raw) => {
            const n = raw === null ? Number.NaN : Number(raw)
            return Number.isFinite(n) ? clampSize(n) : undefined
        },
        serialize: String,
        fallback: () => fallback,
    }
}

/** The system colour scheme; dark when it reports none (or media queries are unavailable). */
export function systemScheme(): "light" | "dark" {
    try {
        if (window.matchMedia("(prefers-color-scheme: dark)").matches) return "dark"
        return window.matchMedia("(prefers-color-scheme: light)").matches ? "light" : "dark"
    } catch {
        return "dark"
    }
}

/** Bumped on every system scheme change, so a computed that resolves "auto" re-evaluates. */
const schemeChanges = ref(0)

/** The theme actually shown: "auto" resolved against the system scheme (reactive to its changes). */
export function effectiveTheme(theme: Theme): Exclude<Theme, "auto"> {
    void schemeChanges.value
    return theme === "auto" ? systemScheme() : theme
}

const FIELDS: {[K in keyof Settings]: Field<K>} = {
    diffPreview: {key: "jailbee.diffPreview", parse: raw => DIFF_PREVIEWS.find(value => String(value) === raw), serialize: String, fallback: () => 10},
    compactTranscript: {key: "jailbee.compactTranscript", parse: raw => raw === "1" ? true : raw === "0" ? false : undefined, serialize: v => v ? "1" : "0", fallback: () => false},
    readerSpeed: {key: 'jailbee.readerSpeed', parse: raw => READER_SPEEDS.find(speed => speed === raw), serialize: String, fallback: () => 'fast'},
    toastDuration: {key: "jailbee.toastDuration", parse: raw => TOAST_DURATIONS.find(value => String(value) === raw), serialize: String, fallback: () => 10},
    menuOrder: {key: "jailbee.menuOrder", parse: raw => MENU_ORDERS.find(order => order === raw), serialize: String, fallback: () => "recent"},
    hideUnavailableMenuItems: {key: "jailbee.hideUnavailableMenuItems", parse: raw => raw === "1" ? true : raw === "0" ? false : undefined, serialize: v => v ? "1" : "0", fallback: () => false},
    einkMode: {key: "jailbee.einkMode", parse: raw => raw === "1" ? true : raw === "0" ? false : undefined, serialize: v => v ? "1" : "0", fallback: () => false},
    previousTheme: {key: "jailbee.previousTheme", parse: raw => THEMES.find(t => t !== "eink" && t === raw), serialize: String, fallback: () => "auto"},
    liveSessionsOnly: {
        key: "jailbee.liveSessionsOnly",
        parse: (raw) => (raw === "1" ? true : raw === "0" ? false : undefined),
        serialize: (v) => (v ? "1" : "0"),
        fallback: () => true,
    },
    sessionContainerCard: {key: "jailbee.sessionContainerCard", parse: raw => raw === "1" ? true : raw === "0" ? false : undefined, serialize: v => v ? "1" : "0", fallback: () => true},
    readerCardOpacity: {
        key: "jailbee.readerCardOpacity",
        parse: raw => {
            const n = Number(raw)
            return Number.isInteger(n) && n >= READER_CARD_OPACITY_RANGE.min && n <= READER_CARD_OPACITY_RANGE.max ? n : undefined
        },
        serialize: String,
        fallback: () => 85,
    },
    containerFilter: {
        key: "jailbee.containerFilter",
        parse: (raw) => (["all", "running", "active"] as const).find(mode => mode === raw),
        serialize: String,
        fallback: () => "all",
    },
    detailsPaneOpen: {key: "jailbee.detailsPaneOpen", parse: raw => raw === "1" ? true : raw === "0" ? false : undefined, serialize: v => v ? "1" : "0", fallback: () => true},
    detailsPaneWidth: {key: "jailbee.detailsPaneWidth", parse: raw => { const n = Number(raw); return raw !== null && Number.isFinite(n) && n >= MIN_PANE_WIDTH && n <= MAX_PANE_WIDTH ? n : undefined }, serialize: String, fallback: () => 360},
    detailsPaneSide: {key: "jailbee.detailsPaneSide", parse: raw => DETAILS_PANE_SIDES.find(side => side === raw), serialize: String, fallback: () => "right"},
    detailsPaneHeight: {
        key: "jailbee.detailsPaneHeight",
        parse: raw => { const n = Number(raw); return raw !== null && Number.isFinite(n) && n >= MIN_PANE_HEIGHT ? n : undefined },
        serialize: value => value === null ? "" : String(value),
        fallback: () => null,
    },
    containerLayout: {
        key: "jailbee.containerLayout",
        parse: raw => raw === "cards" || raw === "list" ? raw : undefined,
        serialize: value => value ?? "",
        fallback: () => null,
    },
    theme: {
        key: "jailbee.theme",
        parse: (raw) => THEMES.find((t) => t === raw),
        serialize: String,
        fallback: () => "auto",
    },
    displayProfile: {
        key: "jailbee.displayProfile",
        parse: (raw) => DISPLAY_PROFILES.find((p) => p === raw),
        serialize: String,
        fallback: () => "normal",
    },
    interfaceScale: {
        key: "jailbee.interfaceScale",
        parse: (raw) => INTERFACE_SCALES.find((scale) => String(scale) === raw),
        serialize: String,
        fallback: () => {
            try { return window.matchMedia("(pointer: coarse)").matches ? 100 : 90 }
            catch { return 90 }
        },
    },
    contentPosition: {
        key: "jailbee.contentPosition",
        parse: raw => { const n = Number(raw); return raw !== null && raw.trim() !== "" && Number.isInteger(n) && n >= 0 && n <= 100 ? n : undefined },
        serialize: String,
        fallback: () => 50,
    },
    contentWidth: {
        key: "jailbee.contentWidth",
        parse: (raw) => {
            if (raw === null) return undefined
            if (Object.hasOwn(LEGACY_WIDTHS, raw)) {
                const value = LEGACY_WIDTHS[raw]
                writeItem("jailbee.contentWidth", String(value))
                return value
            }
            const value = Number(raw)
            return Number.isInteger(value) && value >= 50 && value <= 120 && value % 5 === 0 ? value : undefined
        },
        serialize: String,
        fallback: () => 80,
    },
    pageStep: {
        key: "jailbee.pageStep",
        parse: (raw) => PAGE_STEPS.find((step) => String(step) === raw),
        serialize: String,
        fallback: () => 100,
    },
    bodyFontSize: sizeField<"bodyFontSize">("jailbee.bodyFontSize", 16),
    codeFontSize: sizeField<"codeFontSize">("jailbee.codeFontSize", 14),
    showThinking: {
        key: "jailbee.showThinking",
        parse: (raw) => (raw === "1" ? true : raw === "0" ? false : undefined),
        serialize: (v) => (v ? "1" : "0"),
        fallback: () => false,
    },
    runArtifactScripts: {
        key: "jailbee.runArtifactScripts",
        parse: (raw) => raw === "0" ? false : undefined,
        serialize: (enabled) => enabled ? "1" : "0",
        fallback: () => true,
    },
    followNewMessages: {
        key: "jailbee.followNewMessages",
        parse: (raw) => (raw === "1" ? true : raw === "0" ? false : undefined),
        serialize: (v) => (v ? "1" : "0"),
        fallback: () => true,
    },
    einkFollow: {
        key: "jailbee.einkFollow",
        parse: (raw) => (raw === "1" ? true : raw === "0" ? false : undefined),
        serialize: (v) => (v ? "1" : "0"),
        fallback: () => false,
    },
    agentContext: {
        key: "jailbee.agentContext",
        parse: (raw) => AGENT_CONTEXT_MODES.find((m) => m === raw),
        serialize: String,
        fallback: () => "hidden",
    },
}

function load<K extends keyof Settings>(name: K): Settings[K] {
    const field = FIELDS[name] as Field<K>
    return field.parse(readItem(field.key)) ?? field.fallback()
}

/** The themes the choice offers: the e-ink profile has no dark or auto (which may resolve to dark). */
export function availableThemes(profile: DisplayProfile): readonly Theme[] {
    return profile === "eink" ? THEMES.filter(theme => theme === "light" || theme === "eink") : THEMES
}

/**
 * The theme/profile coupling (ADR 0007): the e-ink theme brings the e-ink
 * profile, and under that profile a theme that is not offered becomes e-ink.
 * Light with the e-ink profile stays valid; returning the profile to normal
 * leaves the theme alone.
 */
function coupled(theme: Theme, profile: DisplayProfile, patch: Partial<Settings>): Pick<Settings, "theme" | "displayProfile"> {
    const displayProfile = patch.theme === "eink" ? "eink" : profile
    return {displayProfile, theme: availableThemes(displayProfile).includes(theme) ? theme : "eink"}
}

function loadAll(): Settings {
    const storedMode = readItem("jailbee.einkMode")
    const oldTheme = load("theme")
    const einkMode = storedMode === null ? oldTheme === "eink" || load("displayProfile") === "eink" : load("einkMode")
    const previousTheme = storedMode === null && oldTheme !== "eink" ? oldTheme : load("previousTheme")
    if (storedMode === null && einkMode) {
        writeItem("jailbee.einkMode", "1")
        writeItem("jailbee.previousTheme", previousTheme)
    }
    return {
        diffPreview: load("diffPreview"),
        readerSpeed: load('readerSpeed'),
        einkMode,
        previousTheme,
        theme: einkMode ? "eink" : (oldTheme === "eink" ? previousTheme : oldTheme),
        displayProfile: einkMode ? "eink" : "normal",
        contentWidth: load("contentWidth"),
        contentPosition: load("contentPosition"),
        pageStep: load("pageStep"),
        interfaceScale: load("interfaceScale"),
        bodyFontSize: load("bodyFontSize"),
        codeFontSize: load("codeFontSize"),
        showThinking: load("showThinking"),
        compactTranscript: load("compactTranscript"),
        runArtifactScripts: load("runArtifactScripts"),
        einkFollow: load("einkFollow"),
        followNewMessages: load("followNewMessages"),
        agentContext: load("agentContext"),
        containerFilter: load("containerFilter"),
        containerLayout: load("containerLayout"),
        detailsPaneOpen: load("detailsPaneOpen"),
        detailsPaneWidth: load("detailsPaneWidth"),
        detailsPaneSide: load("detailsPaneSide"),
        detailsPaneHeight: load("detailsPaneHeight"),
        liveSessionsOnly: load("liveSessionsOnly"),
        sessionContainerCard: load("sessionContainerCard"),
        readerCardOpacity: load("readerCardOpacity"),
        hideUnavailableMenuItems: load("hideUnavailableMenuItems"),
        menuOrder: load("menuOrder"),
        toastDuration: load("toastDuration"),
    }
}

/** The live settings. Read from components; change through `updateSettings`. */
export const settings: Settings = reactive(loadAll())

/** Re-read storage (and the colour scheme) into `settings`. */
export function reloadSettings(): void {
    Object.assign(settings, loadAll())
}

/** Change settings and remember them on this device. */
export function updateSettings(patch: Partial<Settings>): void {
    const next: Partial<Settings> = {...patch}
    if (next.bodyFontSize !== undefined) next.bodyFontSize = clampSize(next.bodyFontSize)
    if (next.codeFontSize !== undefined) next.codeFontSize = clampSize(next.codeFontSize)
    if (next.einkMode !== undefined) {
        if (next.einkMode) {
            next.previousTheme = settings.theme === "eink" ? settings.previousTheme : settings.theme
            next.theme = "eink"
            next.displayProfile = "eink"
        } else {
            next.theme = settings.previousTheme
            next.displayProfile = "normal"
        }
    } else if (next.theme !== undefined || next.displayProfile !== undefined) {
        Object.assign(next, coupled(next.theme ?? settings.theme, next.displayProfile ?? settings.displayProfile, next))
    }
    Object.assign(settings, next)
    for (const name of Object.keys(next) as (keyof Settings)[]) {
        const field = FIELDS[name] as Field<typeof name>
        writeItem(field.key, field.serialize(settings[name] as never))
    }
}

/** Mirror `settings` onto `root` (theme and profile attributes, font-size variables). */
export function startSettings(root: HTMLElement = document.documentElement): void {
    window.addEventListener('storage', event => {
        if (event.key === FIELDS.runArtifactScripts.key || event.key === null) {
            settings.runArtifactScripts = load('runArtifactScripts')
        }
    })
    const applyTheme = () => {
        schemeChanges.value++
        root.dataset.theme = effectiveTheme(settings.theme)
    }
    try {
        window.matchMedia("(prefers-color-scheme: dark)").addEventListener("change", applyTheme)
    } catch { /* Some readers do not expose media query listeners. */ }
    watch(
        () => ({...settings}),
        (s) => {
            applyTheme()
            root.dataset.profile = s.displayProfile
            root.style.setProperty("--content-width", s.contentWidth === "full" ? "none" : `${s.contentWidth}ch`)
            root.style.setProperty("--content-position", String(s.contentPosition / 100))
            root.style.setProperty("--reader-width", s.contentWidth === "full" ? "100%" : `${s.contentWidth}ch`)
            root.style.setProperty("--interface-scale", String(s.interfaceScale / 100))
            root.style.setProperty("--font-size-body", `${s.bodyFontSize}px`)
            root.style.setProperty("--font-size-code", `${s.codeFontSize}px`)
        },
        {immediate: true, flush: "sync"},
    )
}
