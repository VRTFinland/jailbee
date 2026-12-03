<script setup lang="ts">
const props = defineProps<{label: string; tabs: {value: string; label: string; count?: number}[]}>()
const model = defineModel<string>({required: true})
function navigate(event: KeyboardEvent, index: number) {
    let next = index
    if (event.key === 'ArrowRight') next = (index + 1) % props.tabs.length
    else if (event.key === 'ArrowLeft') next = (index + props.tabs.length - 1) % props.tabs.length
    else if (event.key === 'Home') next = 0
    else if (event.key === 'End') next = props.tabs.length - 1
    else return
    event.preventDefault()
    model.value = props.tabs[next]!.value
    const buttons = (event.currentTarget as HTMLElement).parentElement?.querySelectorAll<HTMLButtonElement>('[role="tab"]')
    buttons?.[next]?.focus()
}
</script>
<template>
    <div class="ui-tab-strip" role="tablist" :aria-label="label">
        <button v-for="(tab, index) in tabs" :key="tab.value" class="ui-tab ui-focus-ring" role="tab" :aria-selected="model === tab.value" :tabindex="model === tab.value ? 0 : -1" @click="model = tab.value" @keydown="navigate($event, index)">{{ tab.label }}<template v-if="tab.count !== undefined"> ({{ tab.count }})</template></button>
    </div>
</template>
<style scoped>
.ui-tab-strip { display: flex; border-bottom: 1px solid var(--md-outline-variant); }
.ui-tab { background: transparent; color: var(--md-on-surface-variant); border: 0; border-bottom: var(--md-space-4) solid transparent; padding: var(--md-space-8) var(--md-space-12); min-height: var(--md-target-min); font: inherit; font-weight: var(--md-type-label-large-weight); cursor: pointer; }
.ui-tab[aria-selected="true"] { color: var(--md-primary); border-bottom-color: var(--md-primary); }
[data-theme="eink"] .ui-tab[aria-selected="true"], [data-profile="eink"] .ui-tab[aria-selected="true"] { color: var(--md-on-surface); border-bottom-color: currentColor; font-weight: var(--md-type-emphasis-weight); }
</style>
