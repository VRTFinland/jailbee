<script setup lang="ts">
import {provide} from 'vue'
import {DASHBOARD, Dashboard} from '../dashboard'
import type {ActionMenuEntry, FrontPageView, MenuSection, ViewSettings} from '../protocol'

const props = defineProps<{
    view: FrontPageView
    menus: Record<string, ActionMenuEntry[]>
    sections: MenuSection[]
    settings: ViewSettings
}>()
const dashboard = new Dashboard(() => ({start() {}, stop() {}, send() {}}))
Object.assign(dashboard.state, {
    view: props.view, actionMenus: props.menus, menuSections: props.sections, viewSettings: props.settings,
})
provide(DASHBOARD, dashboard)
</script>

<template><slot /></template>
