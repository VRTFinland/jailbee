<script setup lang="ts">
import Disclosure from './ui/Disclosure.vue'
import IconButton from './ui/IconButton.vue'

defineProps<{count: number; busy?: boolean; clearDisabled?: boolean}>()
const open = defineModel<boolean>('open', {default: false})
defineEmits<{clear: []}>()
</script>

<template>
    <section aria-label="Archive" class="notification-archive">
        <div class="archive-tools">
            <Disclosure v-model:open="open" :label="`Archive (${count})`" />
            <IconButton icon="delete-sweep" label="Clear archive" :busy="busy" :disabled="busy || clearDisabled" @click="$emit('clear')" />
        </div>
        <slot v-if="open" />
    </section>
</template>

<style scoped>
.notification-archive { margin-top: var(--md-space-12); }
.archive-tools { display: flex; align-items: center; gap: var(--md-space-8); }
.archive-tools > .disclosure { flex: 1; min-width: 0; }
</style>
