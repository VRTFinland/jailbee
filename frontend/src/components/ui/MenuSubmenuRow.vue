<script setup lang="ts">
import Icon from './Icon.vue'
import MenuRow from './MenuRow.vue'
import type {IconName} from './material-symbols/paths'

// A submenu trigger is a native button in either shell: Enter/Space and
// ArrowRight all take the same click path, without pointer-release selection.
defineProps<{label: string; icon?: IconName; hotkey?: string; expanded: boolean; menu?: boolean}>()
defineEmits<{open: [origin: HTMLElement]}>()
</script>

<template>
    <MenuRow action :icon="icon" :role="menu ? 'menuitem' : undefined" :tabindex="menu ? -1 : undefined"
        :data-submenu="label" :data-hotkey="hotkey" :aria-haspopup="menu ? 'menu' : undefined" :aria-expanded="expanded"
        @click="$emit('open', $event.currentTarget as HTMLElement)">
        <span class="ui-menu-label">{{ label }}</span><span class="ui-menu-key"><kbd v-if="hotkey" aria-hidden="true">{{ hotkey }}</kbd></span><span class="ui-menu-chevron"><Icon name="forward" size="small" /></span>
    </MenuRow>
</template>
