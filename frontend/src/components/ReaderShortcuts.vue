<script setup lang="ts">
import Dialog from "./ui/Dialog.vue"
import {readerShortcuts} from "../readerShortcuts"

const open = defineModel<boolean>("open", {default: false})
defineEmits<{"close-auto-focus": [event: Event]}>()
</script>

<template>
    <Dialog v-model:open="open" title="Keyboard shortcuts" @close-auto-focus="$emit('close-auto-focus', $event)">
        <template v-if="$slots.trigger" #trigger><slot name="trigger" /></template>
        <dl><template v-for="shortcut in readerShortcuts" :key="shortcut.key"><dt><kbd>{{ shortcut.key }}</kbd></dt><dd>{{ shortcut.description }}</dd></template></dl>
    </Dialog>
</template>
