<script setup lang="ts">
// A container's details in a side panel (#200): docked to the right below the
// title bar, full page height, non-modal so the cards stay usable; a modal
// bottom sheet on a phone. It replaces the hover popup. The caller owns
// whether it is open (the card keeps that in the route); the panel requests
// the details while open and maximises to the container view.
import {computed, nextTick, onBeforeUnmount, onMounted, ref, watch} from "vue"
import {useRouter} from "vue-router"
import type {ContainerDetailsView} from "../../protocol"
import {useDashboard} from "../../dashboard"
import Dialog from "./Dialog.vue"
import IconButton from "./IconButton.vue"
import ContainerDetails from "./ContainerDetails.vue"
import {dockSidePanel} from "./sidePanelDock"
import {CARD_PHONE_PX} from "./breakpoints"

const props = defineProps<{name: string; title: string
    /** Fixed details (the gallery); otherwise they are requested while open. */
    details?: ContainerDetailsView
    /** A `ContainerDetails` section to scroll to once the details arrive. */
    section?: string}>()
const open = defineModel<boolean>("open", {default: false})
const dashboard = useDashboard()
const router = useRouter()
const phone = ref(window.innerWidth < CARD_PHONE_PX)
function resize() { phone.value = window.innerWidth < CARD_PHONE_PX }
onMounted(() => window.addEventListener("resize", resize))
onBeforeUnmount(() => window.removeEventListener("resize", resize))

const fields = computed(() => {
    const prefs = dashboard?.state.cardSettings
    return prefs?.popup ?? (prefs?.fields.length ? prefs.fields.filter(field => field.popup_default !== false).map(field => field.name) : null)
})
const loaded = ref<ContainerDetailsView | null>(null)
const error = ref<string | null>(null)
let cancel: (() => void) | undefined
function request() {
    cancel?.()
    cancel = undefined
    if (props.details) { loaded.value = props.details; return }
    cancel = dashboard?.containerDetails(props.name, (value, message) => {
        if (!open.value) return
        loaded.value = value
        error.value = message ?? null
    })
}
function release() { cancel?.(); cancel = undefined; loaded.value = null; error.value = null }
watch(open, value => { if (value) { error.value = null; request() } else release() }, {immediate: true})
watch(() => props.name, () => { if (open.value) { release(); request() } })
watch(() => dashboard?.state.view, () => { if (open.value) request() })
watch(() => dashboard?.state.connected, () => { if (open.value) request() })

// A docked desktop panel moves the page content out from under itself.
let undock: (() => void) | null = null
watch([open, phone], ([value, isPhone]) => {
    undock?.()
    undock = value && !isPhone ? dockSidePanel() : null
}, {immediate: true})
onBeforeUnmount(() => { undock?.(); cancel?.() })

// Scroll to the asked section once per opening (or per new section), not on
// every details refresh, so the reader's own scrolling is kept.
let scrolledTo: string | null = null
watch([loaded, () => props.section], async ([value, section]) => {
    if (!value) { scrolledTo = null; return }
    if (!section || scrolledTo === section) return
    scrolledTo = section
    await nextTick()
    document.getElementById(`container-${props.name}-${section}`)?.scrollIntoView({block: "start"})
}, {flush: "post"})

function maximize() { void router.push({name: "container", params: {name: props.name}}) }
</script>

<template>
    <Dialog v-model:open="open" :title="title" :placement="phone ? 'sheet' : 'drawer'" :docked="!phone" :data-container-panel="name" :style="{'--dock-bottom': '0px'}" close-label="Close container details">
        <template #controls><IconButton icon="expand-content" label="Open container view" @click="maximize" /></template>
        <ContainerDetails v-if="loaded" :details="loaded" :fields="fields" />
        <p v-else role="status">{{ error ?? 'Loading details…' }}</p>
    </Dialog>
</template>

