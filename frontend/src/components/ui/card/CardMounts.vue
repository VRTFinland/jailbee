<script setup lang="ts">
import {computed, ref} from "vue"
import {useMountActions} from "../../../composables/useMountActions"
import MountRows from "../../MountRows.vue"
import Button from "../Button.vue"
import CardTarget from "../CardTarget.vue"
import Dialog from "../Dialog.vue"
import {mountLabel} from "../exceptions"
import MountCell from "./MountCell.vue"
import {lines, quickTarget, useCard} from "./cardContext"

/** The optional mounts. The whole cell opens their shortcuts and changes nothing by itself. */
const {row, card, quick, openQuick} = useCard()
const facts = computed(() => card.value?.exceptions)
const target = computed(() => quickTarget(quick("mounts"), "Open mount shortcuts"))
const label = computed(() => {
    const mounts = facts.value?.mounts ?? []
    if (!facts.value || facts.value.mounts_known === false) return mounts.length ? `${mounts.length} optional mounts, state unknown` : "Optional mounts unknown"
    return mounts.length ? `${mounts.filter(mount => mount.attached).length} of ${mounts.length} optional mounts attached` : "No optional mounts"
})
const cell = computed(() => ({label: label.value, ...target.value, hint: lines(
    ...(facts.value?.mounts ?? []).map(mount => `${mount.letter} · ${mountLabel(mount, facts.value)}`), target.value.hint)}))

const open = ref(false)
const mounts = useMountActions(() => row.value.name, open)
function details() {
    open.value = false
    openQuick("mounts")
}
</script>

<template>
    <Dialog v-if="quick('mounts')" v-model:open="open" :title="`Mount shortcuts for ${row.short_name}`" placement="popover" close-label="Close mount shortcuts">
        <template #trigger><CardTarget v-bind="cell" reading data-mounts><MountCell :facts="facts" /></CardTarget></template>
        <MountRows :mounts="mounts" quick />
        <div class="more"><Button variant="text" @click="details">All mount details</Button></div>
    </Dialog>
    <CardTarget v-else v-bind="cell" data-mounts><MountCell :facts="facts" /></CardTarget>
</template>

<style scoped>
.more { display: flex; justify-content: flex-end; }
</style>
