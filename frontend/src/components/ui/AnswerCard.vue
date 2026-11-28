<script setup lang="ts">
import type {RenderedAnswer} from '../../protocol'
defineProps<{answers: RenderedAnswer[]}>()
</script>

<template>
    <section class="answer-card" aria-label="Sent answers">
        <div v-for="(answer, index) in answers" :key="index" class="answer-row">
            <div><strong>Q{{ answer.number }}</strong><span v-if="answer.source"> ({{ answer.source }})</span>: {{ answer.value }}</div>
            <div v-if="answer.note" class="answer-note">{{ answer.note }}</div>
        </div>
    </section>
</template>

<style scoped>
.answer-card { min-width: 0; max-width: 100%; overflow-wrap: anywhere; border-left: 2px solid var(--md-primary); padding-left: var(--md-space-12); }
.answer-row + .answer-row { margin-top: var(--md-space-8); }
.answer-note { margin-left: var(--md-space-16); color: var(--md-on-surface-variant); }
</style>
