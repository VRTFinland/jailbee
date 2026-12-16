<script setup lang="ts">
import {computed, ref, useId, watch} from "vue"
import Button from "./ui/Button.vue"
import Dialog from "./ui/Dialog.vue"
import Field from "./ui/Field.vue"
import {isModelIdentifier} from "../modelCommand"

export interface ModelChoice {tier: string; model: string; label: string | null}

const props = defineProps<{choices?: ModelChoice[]; loading?: boolean; current?: string | null; lastConfirmed?: string | null; pending?: boolean}>()
const open = defineModel<boolean>("open", {default: false})
const emit = defineEmits<{select: [model: string]; "close-auto-focus": [event: Event]}>()
const identifier = ref("")
const form = useId()
const model = computed(() => identifier.value.trim())
const valid = computed(() => isModelIdentifier(model.value))
watch(open, value => { if (value) identifier.value = "" })

function select(target: string) {
    if (target === props.current && !props.pending) return
    emit("select", target)
    open.value = false
}
function tierName(tier: string) { return tier.charAt(0).toUpperCase() + tier.slice(1) }
</script>

<template>
    <Dialog v-model:open="open" title="Change model" description="Switch the model for this live session." @close-auto-focus="emit('close-auto-focus', $event)">
        <p v-if="lastConfirmed">Last dashboard-confirmed model: {{ lastConfirmed }}</p>
        <p v-if="loading" role="status">Loading model choices…</p>
        <p v-else-if="!choices?.length">Model choices are unavailable for this session.</p>
        <ul v-else class="model-choices">
            <li v-for="choice in choices" :key="choice.model">
                <Button variant="text" :disabled="choice.model === current && !pending" @click="select(choice.model)">
                    {{ tierName(choice.tier) }}{{ choice.label ? `: ${choice.label}` : '' }}{{ choice.model === current ? ' (current)' : pending && choice.model === lastConfirmed ? ' (cancel pending change)' : '' }}
                </Button>
            </li>
        </ul>
        <form :id="form" @submit.prevent="valid && select(model)">
            <Field v-model="identifier" label="Model identifier" autocomplete="off" />
        </form>
        <template #actions="{close}">
            <Button variant="text" @click="close">Cancel</Button>
            <Button type="submit" :form="form" variant="primary" :disabled="!valid">Switch model</Button>
        </template>
    </Dialog>
</template>
