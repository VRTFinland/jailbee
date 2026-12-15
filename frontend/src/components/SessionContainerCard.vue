<script setup lang="ts">
// The session's container card in the right gutter beside a conversation: sticky,
// never over the transcript, and only when the gutter has room for it.
import {computed, onBeforeUnmount, onMounted, ref} from "vue"
import {useDashboard} from "../dashboard"
import {settings} from "../settings"
import ContainerCard from "./ui/ContainerCard.vue"

/** The narrowest gutter, in rem, that still fits the full card. */
const MIN_GUTTER_REM = 22

const props = defineProps<{container: string | null}>()
const dashboard = useDashboard()
const root = ref<HTMLElement | null>(null)
const gutterRem = ref(0)
let observer: ResizeObserver | null = null

const repo = computed(() => dashboard?.state.view?.repos.find(entry => entry.containers.some(row => row.name === props.container)))
const row = computed(() => repo.value?.containers.find(entry => entry.name === props.container))
const visible = computed(() => settings.sessionContainerCard && settings.contentWidth !== "full" && gutterRem.value >= MIN_GUTTER_REM)

// The page is centred, so the space right of it is the gutter.
function measure() {
    const page = root.value?.parentElement
    const rem = parseFloat(getComputedStyle(document.documentElement).fontSize) || 16
    gutterRem.value = page ? (document.documentElement.clientWidth - page.getBoundingClientRect().right) / rem : 0
}
onMounted(() => {
    measure()
    window.addEventListener("resize", measure)
    if (typeof ResizeObserver !== "undefined" && root.value?.parentElement) {
        observer = new ResizeObserver(measure)
        observer.observe(root.value.parentElement)
    }
})
onBeforeUnmount(() => {
    window.removeEventListener("resize", measure)
    observer?.disconnect()
})
</script>

<template>
    <div ref="root" class="gutter">
        <aside v-if="visible && row" class="gutter-card" data-session-container-card aria-label="Container">
            <ul class="gutter-rows"><ContainerCard :row="row" :prefix="repo?.prefix" /></ul>
        </aside>
    </div>
</template>

<style scoped>
/* Out of flow, right of the page: the transcript's layout never changes. */
.gutter {
    position: absolute;
    top: 0;
    bottom: 0;
    right: 0;
    transform: translateX(100%);
    width: min(26rem, calc((100vw - 100%) / 2));
    pointer-events: none;
    /* Never a scroll anchor: it spans the page, so Chrome would pin to it and undo end jumps. */
    overflow-anchor: none;
}
.gutter-card {
    position: sticky;
    top: calc(var(--session-readable-top) + var(--md-space-16));
    z-index: var(--md-layer-sticky);
    margin: var(--md-space-16) var(--md-space-16) 0 0;
    pointer-events: auto;
}
.gutter-rows { list-style: none; margin: 0; padding: 0; }
</style>
