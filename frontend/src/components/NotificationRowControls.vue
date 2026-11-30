<script setup lang="ts">
// The trailing controls of a notification drawer row (#201): one actions menu
// holding all the row's actions, and a separate × that dismisses it. Both
// slots keep their place when absent (an ongoing row has no ×, a finished one
// without output has no menu), so every row's controls line up.
import IconButton from './ui/IconButton.vue'
import Menu, {type MenuItem} from './ui/Menu.vue'

defineProps<{title: string; items: MenuItem[]; dismissable: boolean}>()
defineEmits<{select: [value: string]; dismiss: []}>()
</script>

<template>
    <span class="row-controls">
        <Menu v-if="items.length" :label="`Actions for ${title}`" :items="items" @select="value => $emit('select', value)">
            <template #trigger><IconButton icon="more-horiz" :label="`Actions for ${title}`" /></template>
        </Menu>
        <span v-else class="row-slot" aria-hidden="true" />
        <IconButton v-if="dismissable" icon="close" :label="`Dismiss ${title}`" @click="$emit('dismiss')" />
        <span v-else class="row-slot" aria-hidden="true" />
    </span>
</template>

<style scoped>
.row-controls { display: flex; align-items: center; }
.row-slot { display: inline-block; width: var(--md-target-min); height: var(--md-target-min); }
</style>
