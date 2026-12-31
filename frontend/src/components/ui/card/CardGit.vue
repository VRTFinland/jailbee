<script setup lang="ts">
import {computed} from "vue"
import {useDashboard} from "../../../dashboard"
import type {QuickKey} from "../../../protocol"
import CardTarget from "../CardTarget.vue"
import ChangeCount from "../ChangeCount.vue"
import Menu from "../Menu.vue"
import SyncBadge from "../SyncBadge.vue"
import {menuIcon, type MenuItem} from "../menuTree"
import {syncLabel} from "../sync"
import {changedLines} from "./cardFormat"
import {lines, menuRefusal, quickTarget, useCard} from "./cardContext"

/** The container's commits against its sync target, then the committed and the uncommitted changes, each with its own diff. */
const {row, card, quick, openQuick} = useCard()
const dashboard = useDashboard()
const git = computed(() => card.value?.git ?? {ahead: null, behind: null})
const applicable = computed(() => git.value.applicable !== false)

const SHORTCUTS: QuickKey[] = ["diff-target", "diff-wt", "git-pull", "git-push", "git-push-pr"]
const entries = computed<MenuItem[]>(() => SHORTCUTS.flatMap(key => {
    const item = quick(key)
    return item ? [{value: key, label: item.label, icon: menuIcon(item.icon ?? (key.startsWith("diff") ? "git-diff" : undefined)),
        ...menuRefusal(item)}] : []
}))
const notes = computed(() => lines(
    !applicable.value && "The container works in the host's own checkout",
    git.value.fallback && "The preferred target is unavailable; compared with the host branch instead",
    git.value.target_missing && "The container does not have the target's commit yet, so how far behind is not known"))

function changes(diff: string | null | undefined, subject: string, against: string) {
    if (!applicable.value) return `${subject}: not applicable`
    const counts = changedLines(diff)
    return `${subject} ${against}: ${!counts ? "unknown" : !counts.added && !counts.removed ? "none" : `${counts.added} lines added, ${counts.removed} removed`}`
}
const comparisons = computed(() => ([
    {key: "diff-target" as const, sign: "Δ", diff: git.value.diff, label: changes(git.value.diff, "Committed changes", git.value.ref_label ?? "vs sync target"), hint: "Says nothing about uncommitted changes"},
    {key: "diff-wt" as const, sign: "WT", diff: git.value.wt, label: changes(git.value.wt, "Uncommitted changes", "to tracked files"), hint: "Working tree compared with the last commit"},
]).map(entry => {
    const target = quickTarget(quick(entry.key), "Open the diff")
    return {...entry, target, hint: lines(entry.hint, target.hint)}
}))
</script>

<template>
    <div role="group" aria-label="Git">
        <div class="cell">
            <Menu v-if="dashboard && entries.length" :label="`Git of ${row.short_name}`" :items="entries" @select="openQuick($event as QuickKey)">
                <template #trigger><CardTarget action class="center" :label="syncLabel(git)" :hint="lines(notes, 'Open Git shortcuts')" :data-sync="git.target ?? undefined" :data-fallback="git.fallback || undefined" data-git><SyncBadge fixed :git="git" /></CardTarget></template>
            </Menu>
            <CardTarget v-else class="center" :label="syncLabel(git)" :hint="notes" :data-sync="git.target ?? undefined" :data-fallback="git.fallback || undefined" data-git><SyncBadge fixed :git="git" /></CardTarget>
        </div>
        <div class="cell changes">
            <CardTarget v-for="entry in comparisons" :key="entry.key" class="center" :label="entry.label" v-bind="entry.target" :hint="entry.hint" reading :data-diff="entry.key" @activate="openQuick(entry.key)">
                <ChangeCount :sign="entry.sign" :diff="entry.diff" :applicable="applicable" />
            </CardTarget>
        </div>
    </div>
</template>

<style scoped>
.cell { display: grid; grid-template-rows: minmax(0, 1fr); min-width: 0; }
.cell > :deep(span:has(> [data-card-target])) { display: grid; min-width: 0; }
.changes { grid-template-columns: repeat(2, minmax(0, 1fr)); }
.changes > :last-child { border-inline-start: 1px solid var(--md-hairline); }
.center { justify-content: center; }
/* `+125k` stays between the dividers, beside its sign or below it. */
@container (max-width: 21.5rem) {
    .changes { margin-inline: calc(-1 * var(--md-container-card-column-inset)); font-size: var(--md-container-card-change); }
}
</style>
