<script setup lang="ts">
import {computed, ref, useId, watch} from 'vue'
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
// A text prompt with suggestions is a combobox: typing filters the list (anywhere in the
// suggestion, like the terminal's Tab completion) and picking a row fills the field. With
// `must_match` only a suggestion can be answered.
const suggestions = computed(() => props.prompt.kind === 'text' ? props.prompt.completions ?? [] : [])
const mustMatch = computed(() => suggestions.value.length > 0 && props.prompt.must_match === true)
const query = computed(() => String(value.value).trim().toLowerCase())
const matches = computed(() => suggestions.value.filter(s => s.toLowerCase().includes(query.value)))
const listOpen = ref(false)
const active = ref(-1)
const listId = useId()
const matched = computed(() => !mustMatch.value || suggestions.value.includes(String(value.value).trim()))
function choose(suggestion: string) {
    value.value = suggestion
    listOpen.value = false
    active.value = -1
}
function typed() {
    listOpen.value = true
    active.value = -1
}
function comboKey(event: KeyboardEvent) {
    if (!suggestions.value.length) return
    if (event.key === 'ArrowDown' || event.key === 'ArrowUp') {
        event.preventDefault()
        listOpen.value = true
        const count = matches.value.length
        if (count) active.value = active.value < 0 ? (event.key === 'ArrowDown' ? 0 : count - 1) : (active.value + (event.key === 'ArrowDown' ? 1 : -1) + count) % count
    } else if (event.key === 'Enter' && listOpen.value && active.value >= 0) {
        event.preventDefault()
        choose(matches.value[active.value]!)
    } else if (event.key === 'Escape' && listOpen.value) {
        event.stopPropagation()
        listOpen.value = false
    }
}
function answer() {
    if (!disabled.value && matched.value) emit('answer', value.value)
}
</script>
<template>
    <form class="ui-command-question" @submit.prevent="answer">
        <fieldset :disabled="disabled">
            <legend>{{ prompt.question }}</legend>
            <div v-if="prompt.detail" class="ui-command-detail" role="region" aria-label="Question details" tabindex="0">{{ prompt.detail }}</div>
            <p v-if="prompt.error" role="alert">{{ prompt.error }}</p>
            <template v-if="prompt.kind === 'confirm'" />
            <template v-else-if="prompt.kind === 'choose_one' || prompt.kind === 'choose_many'">
                <label v-for="option in prompt.options" :key="option.id" class="ui-command-option">
                    <input v-model="value" :type="prompt.kind === 'choose_one' ? 'radio' : 'checkbox'" :value="option.id" name="choice">
                    <span>{{ option.title }}<small v-if="option.description">{{ option.description }}</small></span>
                </label>
            </template>
            <template v-else-if="suggestions.length">
                <Field v-model="value as string" :label="prompt.question" autocomplete="off" role="combobox" aria-autocomplete="list"
                    :aria-expanded="listOpen && matches.length > 0" :aria-controls="listId"
                    :aria-activedescendant="active >= 0 ? `${listId}-${active}` : undefined"
                    :error="mustMatch && String(value).trim() && !matched ? 'Choose one of the suggestions' : undefined"
                    @input="typed" @focus="listOpen = true" @keydown="comboKey" />
                <ul v-show="listOpen && matches.length" :id="listId" role="listbox" :aria-label="`${prompt.question} suggestions`" class="ui-command-suggestions">
                    <li v-for="(suggestion, index) in matches" :id="`${listId}-${index}`" :key="suggestion" role="option" class="ui-option ui-state-layer"
                        :aria-selected="suggestion === value" :data-highlighted="index === active ? '' : undefined" @mousedown.prevent @click="choose(suggestion)">{{ suggestion }}</li>
                </ul>
            </template>
            <Field v-else v-model="value as string" :label="prompt.question" :type="prompt.kind === 'secret' ? 'password' : 'text'" autocomplete="off" />
        </fieldset>
        <p v-if="!canAnswer" role="status">{{ reason || 'Answer in a local dashboard' }}</p>
        <div class="ui-command-actions">
            <Button @click="emit('later')">Later</Button>
            <Button data-cancel :disabled="disabled" @click="emit('cancel')">Cancel</Button>
            <template v-if="prompt.kind === 'confirm'">
                <Button data-answer="no" :disabled="disabled" @click="emit('answer', false)">No</Button>
                <Button data-answer="yes" :variant="prompt.destructive ? 'danger' : 'primary'" :disabled="disabled" @click="emit('answer', true)">Yes</Button>
            </template>
            <Button v-else type="submit" :variant="prompt.destructive ? 'danger' : 'primary'" :disabled="disabled || (prompt.kind === 'choose_one' && !value) || !matched">OK</Button>
        </div>
    </form>
</template>
<style src="./state-layer.css"></style>
<style src="./overlays.css"></style>
<style scoped>
.ui-command-question { display: grid; gap: var(--md-space-16); }
fieldset { min-width: 0; margin: 0; padding: var(--md-space-16); border: 1px solid var(--md-outline-variant); border-radius: var(--md-shape-medium); }
legend { font-weight: var(--md-type-emphasis-weight); }
.ui-command-detail { max-height: 12rem; overflow: auto; white-space: pre-wrap; overflow-wrap: anywhere; }
.ui-command-option { display: flex; align-items: center; min-height: var(--md-target-row); gap: var(--md-space-12); cursor: pointer; }
.ui-command-option input { accent-color: var(--md-primary); }
small { display: block; color: var(--md-on-surface-variant); }
.ui-command-suggestions { list-style: none; margin: var(--md-space-4) 0 0; padding: var(--md-space-4); max-height: 12rem; overflow-y: auto; border: 1px solid var(--md-outline-variant); border-radius: var(--md-shape-small); background: var(--md-surface-container-lowest); }
.ui-command-suggestions li[aria-selected="true"] { background: var(--md-primary-container); color: var(--md-on-primary-container); }
.ui-command-suggestions li[data-highlighted] { background: var(--md-surface-container-highest); }
.ui-command-actions { display: flex; flex-wrap: wrap; justify-content: flex-end; gap: var(--md-space-8); }
</style>
