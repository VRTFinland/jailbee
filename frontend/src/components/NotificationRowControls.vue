<script setup lang="ts">
// At most three buttons: Stop, then a sole action as an icon button (several share a
// ⋮ menu), then the row's ×. Stop and × show whenever they apply.
import IconButton from './ui/IconButton.vue'
import Menu, {type MenuItem} from './ui/Menu.vue'

defineProps<{title: string; items: MenuItem[]; dismissable: boolean; stop?: boolean}>()
defineEmits<{select: [value: string]; dismiss: []; stop: []}>()
</script>

<template>
    <span class="row-controls">
        <IconButton v-if="stop" icon="stopped" :label="`Stop: ${title}`" @click.stop="$emit('stop')" />
        <IconButton v-if="items.length === 1" :icon="items[0]!.icon ?? 'more-horiz'" :disabled="items[0]!.disabled" :label="`${items[0]!.label}: ${title}`" @click.stop="$emit('select', items[0]!.value)" />
        <Menu v-else-if="items.length > 1" :label="`Actions for ${title}`" :items="items" @select="value => $emit('select', value)">
            <template #trigger><IconButton icon="more-horiz" :label="`Actions for ${title}`" /></template>
        </Menu>
        <IconButton v-if="dismissable" icon="close" :label="`Dismiss ${title}`" @click.stop="$emit('dismiss')" />
    </span>
</template>

<style scoped>
.row-controls { display: flex; align-items: center; flex: none; }
</style>
