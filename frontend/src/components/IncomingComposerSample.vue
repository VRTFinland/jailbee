<script setup lang="ts">
// Seed an actual question arrival instead of duplicating composer state in the gallery.
import {nextTick, onMounted, ref} from 'vue'
import AgentComposer from './AgentComposer.vue'
import type {Question} from '../questions'
const props = defineProps<{reviewed?: boolean}>()
const composer = ref<InstanceType<typeof AgentComposer> | null>(null)
const sample = ref<HTMLElement | null>(null)
const set = ref<{questions: Question[]} | null>(null)
onMounted(async () => {
    set.value = {questions: [{number: '1', title: 'Choose an approach', body: 'Which approach?', options: [{letter: 'a', text: 'Keep the current approach'}], recommendation: 'a', start: 0, end: 1}]}
    if (props.reviewed) {
        await nextTick()
        await composer.value?.openAnswers()
        sample.value?.querySelector<HTMLInputElement>('input[type=radio]:checked')?.click()
        await composer.value?.focusMessage()
    }
})
</script>

<template>
    <div ref="sample"><AgentComposer ref="composer" :data-reviewed="reviewed || undefined" data-incoming-composer :available="true" :initial-expanded="true" :set="set" draft="An in-progress message while questions arrive." /></div>
</template>
