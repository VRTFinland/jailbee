<script setup lang="ts" generic="T">
import type {Submenus} from './useSubmenus'
import './overlays.css'

const props = defineProps<{label: string; navigation: Submenus<T>; menu?: boolean}>()
const {path, flyout, setPanel, pointerOver, pointerOut, pointerMove} = props.navigation
</script>

<template>
    <template v-for="(entry, level) in [null, ...path]" :key="level">
        <div v-if="flyout || level === path.length" :ref="el => setPanel(level, el as HTMLElement | null)"
            data-submenu-level :class="level && flyout ? 'ui-popup ui-submenu-flyout' : 'ui-submenu-root'"
            :role="level && flyout ? (menu ? 'menu' : 'group') : undefined" :aria-label="level && flyout ? entry?.label : undefined"
            @pointermove="pointerMove" @pointerover="pointerOver" @pointerout="pointerOut">
            <slot :entry="entry?.value" :level="level" :title="[label, ...path.slice(0, level).map(crumb => crumb.label)].join(' / ')"
                :replace="Boolean(level && !flyout)" :active="level === path.length" />
        </div>
    </template>
</template>
