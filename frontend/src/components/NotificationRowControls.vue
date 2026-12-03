<script setup lang="ts">
// A sole action is immediate; multiple actions share a menu. Dismiss stays separate.
import IconButton from './ui/IconButton.vue'
import Menu, {type MenuItem} from './ui/Menu.vue'

defineProps<{title: string; items: MenuItem[]; dismissable: boolean}>()
defineEmits<{select: [value: string]; dismiss: []}>()
</script>

<template>
    <span class="row-controls">
        <IconButton v-if="items.length === 1" :icon="items[0]!.icon ?? 'open-in-new'" :disabled="items[0]!.disabled" :label="`${items[0]!.label}: ${title}`" @click.stop="$emit('select', items[0]!.value)" />
        <Menu v-else-if="items.length > 1" :label="`Actions for ${title}`" :items="items" @select="value => $emit('select', value)">
            <template #trigger><IconButton icon="more-horiz" :label="`Actions for ${title}`" /></template>
        </Menu>
        <IconButton v-if="dismissable" icon="close" :label="`Dismiss ${title}`" @click="$emit('dismiss')" />
    </span>
</template>

<style scoped>
.row-controls { display: flex; align-items: center; }
</style>
