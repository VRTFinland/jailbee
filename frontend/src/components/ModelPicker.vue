<script setup lang="ts">
import {computed, ref, useId, watch} from "vue"
import Button from "./ui/Button.vue"
import Dialog from "./ui/Dialog.vue"
import Field from "./ui/Field.vue"

const open = defineModel<boolean>("open", {default: false})
const emit = defineEmits<{select: [model: string]; "close-auto-focus": [event: Event]}>()
const identifier = ref("")
const form = useId()
const model = computed(() => identifier.value.trim())
const valid = computed(() => /^[A-Za-z0-9][A-Za-z0-9._:/@-]{0,127}(?:\[1m\])?$/.test(model.value))
watch(open, value => { if (value) identifier.value = "" })

function select() {
    if (!valid.value) return
    emit("select", model.value)
    open.value = false
}
</script>

<template>
    <Dialog v-model:open="open" title="Change model" description="Switch the model for this live session." @close-auto-focus="emit('close-auto-focus', $event)">
        <form :id="form" @submit.prevent="select">
            <Field v-model="identifier" label="Model identifier" autocomplete="off" />
        </form>
        <template #actions="{close}">
            <Button variant="text" @click="close">Cancel</Button>
            <Button type="submit" :form="form" variant="primary" :disabled="!valid">Switch model</Button>
        </template>
    </Dialog>
</template>
