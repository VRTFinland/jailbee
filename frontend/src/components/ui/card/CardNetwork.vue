<script setup lang="ts">
import {computed} from "vue"
import {deadlineMoved, deadlineRenewed, useConfirmedActions, useDeadline} from "../../../composables/useConfirmedActions"
import type {QuickKey} from "../../../protocol"
import CardTarget from "../CardTarget.vue"
import Icon from "../Icon.vue"
import Menu from "../Menu.vue"
import Spinner from "../Spinner.vue"
import {looseLabel, looseTime} from "../exceptions"
import {menuIcon, type MenuEntry} from "../menuTree"
import {lines, menuRefusal, quickTarget, useCard} from "./cardContext"
import {capped} from "./cardFormat"

/** The network mode with its choices, and the extra egress entries with their settings. */
const {row, card, quick, openQuick} = useCard()
const until = useDeadline()
const facts = computed(() => card.value?.exceptions)
const mode = computed(() => facts.value?.loose ? "loose" : card.value?.network ?? null)
const reading = computed(() => {
    if (mode.value === "strict") return {icon: "lock" as const, strict: true, label: "Strict network", figure: "", left: ""}
    if (mode.value !== "loose") return {icon: undefined, label: "Network mode unknown", figure: "?", left: ""}
    return facts.value?.loose ? {icon: "globe" as const, label: "Loose network", figure: looseTime(facts.value), left: looseLabel(facts.value)}
        : {icon: "globe" as const, label: "Loose network", figure: "?", left: "time left unknown"}
})

/** `23h` and `58m`: a narrow card has room for the largest unit alone. */
const time = computed(() => /^(\d+[dh])(\d.*)$/.exec(reading.value.figure)?.slice(1) ?? [reading.value.figure])

const MODES: QuickKey[] = ["net-strict", "net-loose-15m", "net-loose-1h", "net-loose-never"]
const LOOSE_FOR: Partial<Record<QuickKey, number>> = {"net-loose-15m": 15 * 60_000, "net-loose-1h": 60 * 60_000}
const choices = computed(() => MODES.flatMap(key => quick(key) ?? []))
const entries = computed<MenuEntry[]>(() => {
    const entry = (key: QuickKey) => {
        const item = quick(key)
        return item ? [{value: key, label: item.label, icon: menuIcon(item.icon), ...menuRefusal(item),
            ...running.value !== undefined ? {disabled: true} : {}}] : []
    }
    const settings = entry("egress").map(item => ({...item, label: "Egress settings", disabled: quick("egress")?.disabled}))
    return [{kind: "group", items: MODES.flatMap(entry)}, ...settings.length ? [{kind: "group" as const, items: settings}] : []]
})
const KEY = "mode"
const {pending, failures, run} = useConfirmedActions<string>(() => row.value.name, "The network was not changed.")
const running = computed(() => pending.value.get(KEY)?.value)
const failure = computed(() => failures.value.get(KEY))
const deadline = () => facts.value?.loose ? until(facts.value.loose_seconds_left) : null
function choose(value: string) {
    const key = value as QuickKey
    if (key === "egress") { openQuick(key); return }
    const item = quick(key)
    if (!item) return
    const wasLoose = mode.value === "loose", was = deadline()
    void run(KEY, item, {value: item.label,
        confirmed: () => key === "net-strict" ? mode.value === "strict"
            : mode.value === "loose" && (!wasLoose || (key === "net-loose-never" ? deadline() === null : deadlineMoved(was, deadline()))),
        renewed: finishedAt => mode.value === "loose" && !!LOOSE_FOR[key] && deadlineRenewed(deadline(), finishedAt, LOOSE_FOR[key]),
        unconfirmed: "The change was not confirmed. Showing the current mode."})
}

const egress = computed(() => facts.value?.egress ?? [])
const egressKnown = computed(() => !!facts.value && facts.value.egress_known !== false)
const egressTarget = computed(() => quickTarget(quick("egress"), "Open egress settings"))
const egressLabel = computed(() => egressKnown.value ? `${egress.value.length} extra egress ${egress.value.length === 1 ? "entry" : "entries"}` : "Extra egress unknown")
</script>

<template>
    <Menu v-if="choices.length" :label="`Network of ${row.short_name}`" :items="entries" @select="choose">
        <template #trigger>
            <CardTarget action class="figure" :label="reading.label" reading data-network
                :hint="lines(reading.left, running && `Changing to: ${running}`, failure && `Last change failed: ${failure}`, 'Open network choices')">
                <Spinner v-if="running" class="busy" /><Icon v-else-if="reading.icon" :name="reading.icon" size="extra-small" :data-strict="reading.strict" /><span v-if="time[0]">{{ time[0] }}<span v-if="time[1]" class="minor">{{ time[1] }}</span></span>
            </CardTarget>
        </template>
        <template v-if="failure" #leading><p class="ui-field-error" role="alert">{{ failure }}</p></template>
    </Menu>
    <CardTarget v-else class="figure" :label="reading.label" :hint="reading.left" data-network><Icon v-if="reading.icon" :name="reading.icon" size="extra-small" :data-strict="reading.strict" /><span v-if="time[0]">{{ time[0] }}<span v-if="time[1]" class="minor">{{ time[1] }}</span></span></CardTarget>
    <CardTarget v-if="egress.length || !egressKnown" class="figure" :label="egressLabel" v-bind="egressTarget" :hint="lines(...egress, egressTarget.hint)" reading data-egress @activate="openQuick('egress')"><span class="extra"><Icon name="shield" size="extra-small" />{{ egressKnown ? `+${capped(egress.length)}` : "?" }}</span></CardTarget>
</template>

<style scoped>
.figure { justify-content: center; gap: var(--md-container-card-inset); font-size: var(--md-container-card-access); white-space: nowrap; }
.figure > svg { flex: none; }
[data-strict] { background: var(--md-indicator-surface); color: var(--md-indicator-network); }
.busy { width: var(--md-icon-extra-small); height: var(--md-icon-extra-small); }
.extra { display: inline-flex; align-items: center; gap: var(--md-container-card-inset); background: var(--md-indicator-surface); color: var(--md-indicator-network); }
@container (max-width: 23.5rem) { .minor { display: none; } }
</style>
