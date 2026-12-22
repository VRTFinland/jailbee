<script setup lang="ts">
import {onBeforeUnmount, onMounted, ref} from "vue"
import {getToken} from "../../api"
import Dialog from "./Dialog.vue"

const props = withDefaults(defineProps<{url: string; alt?: string; href?: string}>(), {alt: "Pasted image"})
const emit = defineEmits<{open: [MouseEvent]}>()
const root = ref<HTMLElement | null>(null)
const image = ref<string | null>(null)
const failed = ref(false)
let observer: IntersectionObserver | undefined
let objectUrl: string | undefined
let disposed = false
async function load() {
    observer?.disconnect()
    try {
        const token = getToken()
        const response = await fetch(props.url, {headers: token ? {Authorization: `Bearer ${token}`} : {}})
        if (!response.ok) throw new Error("Image unavailable")
        const blob = await response.blob()
        if (disposed) return
        objectUrl = URL.createObjectURL(blob)
        image.value = objectUrl
    } catch {
        if (!disposed) failed.value = true
    }
}
onMounted(() => {
    if (typeof IntersectionObserver === "undefined") { void load(); return }
    observer = new IntersectionObserver(entries => {
        if (entries.some(entry => entry.isIntersecting)) void load()
    })
    if (root.value) observer.observe(root.value)
})
onBeforeUnmount(() => {
    disposed = true
    observer?.disconnect()
    if (objectUrl) URL.revokeObjectURL(objectUrl)
})
</script>

<template>
    <div ref="root" class="transcript-image">
        <a v-if="image && href" :href="href" class="image-trigger ui-focus-ring" aria-label="Open image full size" @click="emit('open', $event)">
            <img :src="image" :alt="props.alt" loading="lazy" @error="image = null; failed = true">
        </a>
        <Dialog v-else-if="image" title="Image" close-label="Close image" preserve-scroll>
            <template #trigger>
                <button class="image-trigger ui-focus-ring" type="button" aria-label="Open image full size">
                    <img :src="image" :alt="props.alt" loading="lazy" @error="image = null; failed = true">
                </button>
            </template>
            <div class="image-viewport" tabindex="0" role="region" aria-label="Original size image, scroll to inspect">
                <img class="full-image" :src="image" :alt="`${props.alt} full size`">
            </div>
        </Dialog>
        <p v-else-if="failed">Image unavailable.</p>
        <p v-else>Loading image...</p>
    </div>
</template>

<style scoped>
.transcript-image { max-width: 100%; }
.image-trigger { display: block; min-width: var(--md-target-min); min-height: var(--md-target-min); max-width: 100%; padding: 0; border: 0; background: transparent; cursor: pointer; }
.image-trigger img { display: block; max-width: 100%; max-height: var(--md-layout-image-height); object-fit: contain; }
.image-viewport { overflow: auto; max-height: var(--md-layout-image-full-height); }
.full-image { display: block; max-width: none; height: auto; }
</style>
