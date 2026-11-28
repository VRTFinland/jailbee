<script setup lang="ts">
import {computed, ref, watch} from 'vue'
import type {CommandPrompt} from '../../protocol'
import Button from './Button.vue'
import Field from './Field.vue'
const props = withDefaults(defineProps<{prompt: CommandPrompt; canAnswer?: boolean; reason?: string | null; pending?: boolean}>(), {canAnswer: true, reason: null, pending: false})
const emit = defineEmits<{answer: [value: boolean | string | string[]]; cancel: []; later: []}>()
const value = ref<boolean | string | string[]>('')
watch(() => props.prompt.id, () => {
    const prompt = props.prompt
    value.value = prompt.default ?? (prompt.kind === 'confirm' ? false : prompt.kind === 'choose_many' ? [] : '')
}, {immediate: true})
const disabled = computed(() => !props.canAnswer || props.pending)
function answer() {
    if (!disabled.value) emit('answer', value.value)
}
</script>
<template>
    <form class="ui-command-question" @submit.prevent="answer">
        <fieldset :disabled="disabled">
            <legend>{{ prompt.question }}</legend>
            <p v-if="prompt.detail">{{ prompt.detail }}</p>
            <p v-if="prompt.error" role="alert">{{ prompt.error }}</p>
            <template v-if="prompt.kind === 'confirm'">
                <label v-for="choice in [true, false]" :key="String(choice)" class="ui-command-option">
                    <input v-model="value" type="radio" :value="choice" name="confirmation">{{ choice ? 'Yes' : 'No' }}
                </label>
            </template>
            <template v-else-if="prompt.kind === 'choose_one' || prompt.kind === 'choose_many'">
                <label v-for="option in prompt.options" :key="option.id" class="ui-command-option">
                    <input v-model="value" :type="prompt.kind === 'choose_one' ? 'radio' : 'checkbox'" :value="option.id" name="choice">
                    <span>{{ option.title }}<small v-if="option.description">{{ option.description }}</small></span>
                </label>
            </template>
            <Field v-else v-model="value as string" :label="prompt.question" :type="prompt.kind === 'secret' ? 'password' : 'text'" autocomplete="off" />
        </fieldset>
        <p v-if="!canAnswer" role="status">{{ reason || 'Answer in a local dashboard' }}</p>
        <div class="ui-command-actions">
            <Button @click="emit('later')">Later</Button>
            <Button data-cancel :disabled="disabled" @click="emit('cancel')">Cancel</Button>
            <Button type="submit" :variant="prompt.destructive ? 'danger' : 'primary'" :disabled="disabled || (prompt.kind === 'choose_one' && !value)">Answer</Button>
        </div>
    </form>
</template>
<style scoped>
.ui-command-question { display: grid; gap: var(--md-space-16); }
fieldset { min-width: 0; margin: 0; padding: var(--md-space-16); border: 1px solid var(--md-outline-variant); border-radius: var(--md-shape-medium); }
legend { font-weight: var(--md-type-emphasis-weight); }
.ui-command-option { display: flex; align-items: center; min-height: var(--md-target-row); gap: var(--md-space-12); cursor: pointer; }
.ui-command-option input { accent-color: var(--md-primary); }
small { display: block; color: var(--md-on-surface-variant); }
.ui-command-actions { display: flex; flex-wrap: wrap; justify-content: flex-end; gap: var(--md-space-8); }
</style>
