<script setup lang="ts">
// A sole action is immediate; multiple actions share a menu. Dismiss stays separate.
import IconButton from './ui/IconButton.vue'
import Menu, {type MenuItem} from './ui/Menu.vue'

defineProps<{title: string; items: MenuItem[]; dismissable: boolean}>()
defineEmits<{select: [value: string]; dismiss: []}>()
</script>

<template>
    <span class="row-controls">
        <IconButton v-if="items.some(item => item.value === 'stop')" icon="stopped" :label="`Stop: ${title}`" @click.stop="$emit('select', 'stop')" />
        <IconButton v-if="items.filter(item => item.value !== 'stop').length === 1" :icon="items.filter(item => item.value !== 'stop')[0]!.icon ?? 'more-horiz'" :disabled="items.filter(item => item.value !== 'stop')[0]!.disabled" :label="`${items.filter(item => item.value !== 'stop')[0]!.label}: ${title}`" @click.stop="$emit('select', items.filter(item => item.value !== 'stop')[0]!.value)" />
        <Menu v-else-if="items.filter(item => item.value !== 'stop').length > 1" :label="`Actions for ${title}`" :items="items.filter(item => item.value !== 'stop')" @select="value => $emit('select', value)">
            <template #trigger><IconButton icon="more-horiz" :label="`Actions for ${title}`" /></template>
        </Menu>
        <IconButton v-if="dismissable" icon="close" :label="`Dismiss ${title}`" @click="$emit('dismiss')" />
    </span>
</template>

<style scoped>
.row-controls { display: flex; align-items: center; }
</style>
