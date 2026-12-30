<script setup lang="ts">
import {computed} from 'vue'
import {useRouter} from 'vue-router'
import {presentContextActions, useContextActions} from '../composables/contextActions'
import {useDashboard} from '../dashboard'
import type {RepoRow} from '../protocol'
import ContextActionViews from './ContextActionViews.vue'
import IconButton from './ui/IconButton.vue'
import Menu from './ui/Menu.vue'
import {actionMenuEntries, flatMenuItems} from './ui/menuTree'
import RepoCounts from './ui/RepoCounts.vue'
import {cardStatus} from './ui/status'

const props = withDefaults(defineProps<{repo: RepoRow; folded?: boolean
    /** Whether Tab reaches the controls; in the card grid only once the heading has focus. */
    tabbable?: boolean}>(), {folded: undefined, tabbable: true})
const tabindex = computed(() => props.tabbable ? undefined : -1)
const emit = defineEmits<{fold: []}>()
const dashboard = useDashboard()
const router = useRouter()
const actions = useContextActions()
const source = computed(() => dashboard?.state.repositoryMenus[props.repo.prefix] ?? [])
const items = computed(() => actionMenuEntries(presentContextActions(source.value), dashboard?.state.menuSections))
const counts = computed(() => {
    const result = {waiting: 0, working: 0, error: 0}
    for (const row of props.repo.containers) {
        const {status} = cardStatus(row)
        if (status === 'waiting' || status === 'error') result[status]++
        if (status === 'busy') result.working++
    }
    return result
})

function select(value: string) {
    const item = flatMenuItems(source.value).find(item => item.id === value)
    if (item) actions.select(item)
    else if (value === 'client:session-history') void router.push({name: 'repo-sessions', params: {prefix: props.repo.prefix}})
    else void dashboard?.runMenuItem(value)
}
</script>

<template>
    <span class="heading">
        <IconButton v-if="folded !== undefined" :icon="folded ? 'forward' : 'expand'"
            :label="`${folded ? 'Expand' : 'Collapse'} repository ${repo.prefix}`" :aria-expanded="!folded" :tabindex="tabindex" @click="emit('fold')" />
        <span class="repo-title">
            <router-link :to="{name: 'repo', params: {prefix: repo.prefix}}" :tabindex="tabindex">{{ repo.prefix }}</router-link>
            <RepoCounts v-bind="counts" />
        </span>
        <Menu v-if="dashboard" :label="`Actions for repository ${repo.prefix}`" :items="items" @select="select">
            <template #trigger><IconButton data-row-menu icon="menu" :tabindex="tabindex" :label="`Actions for repository ${repo.prefix}`" /></template>
        </Menu>
        <ContextActionViews :actions="actions" />
    </span>
</template>

<style scoped>
.heading { display: flex; align-items: center; gap: var(--md-space-12); }
.repo-title { display: flex; flex-wrap: wrap; align-items: center; gap: var(--md-space-12); min-width: 0; }
.repo-title a { color: inherit; text-decoration: none; overflow-wrap: anywhere; }
.repo-title a:hover { text-decoration: underline; }
</style>
