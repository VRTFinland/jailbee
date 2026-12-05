<script setup lang="ts">
// Seed an actual question arrival instead of duplicating composer state in the gallery.
import {onMounted, ref} from 'vue'
import AgentComposer from './AgentComposer.vue'
import type {Question} from '../questions'
const set = ref<{questions: Question[]} | null>(null)
onMounted(() => {
    set.value = {questions: [{number: '1', title: 'Choose an approach', body: 'Which approach?', options: [{letter: 'a', text: 'Keep the current approach'}], recommendation: 'a', start: 0, end: 1}]}
})
</script>

<template>
    <AgentComposer data-incoming-composer :available="true" :initial-expanded="true" :set="set" draft="An in-progress message while questions arrive." />
</template>
