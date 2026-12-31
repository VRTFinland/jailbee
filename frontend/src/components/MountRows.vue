<script setup lang="ts">
import type {useMountActions} from "../composables/useMountActions"
import Button from "./ui/Button.vue"
import ListRow from "./ui/ListRow.vue"
import StaleNotice from "./ui/StaleNotice.vue"
import Spinner from "./ui/Spinner.vue"
import Switch from "./ui/Switch.vue"

/** A container's mounts with their actions, for the Mounts drawer and the card's shortcuts. */
const props = defineProps<{mounts: ReturnType<typeof useMountActions>
    /** Only what may change or needs a look, without descriptions and paths. */
    quick?: boolean}>()
const {notice, stale, loading, error, pending, failures, attach, detach} = props.mounts
const shown = () => props.mounts.mounts.value.filter(mount => !props.quick || mount.category !== "permanent")
const words = (mount: ReturnType<typeof shown>[number]) => (props.quick ? [mount.state, mount.reason]
    : [mount.description, mount.path, mount.state, mount.reason]).filter(Boolean).join(" · ")
</script>

<template>
    <p v-if="notice" role="status">{{ notice }}</p>
    <p v-if="error" role="alert">{{ error }}</p>
    <p v-else-if="loading && !shown().length">Loading mounts…</p>
    <p v-else-if="!shown().length && !notice">No optional mounts.</p>
    <ul v-if="!error">
        <ListRow v-for="mount in shown()" :key="mount.kind" :title="mount.kind" :secondary="words(mount)" :data-category="mount.category" wrap>
            <p v-if="failures.has(mount.kind)" class="ui-field-error" role="alert">{{ failures.get(mount.kind) }}</p>
            <template v-if="mount.category === 'optional' && !notice" #trailing>
                <Spinner v-if="pending.has(mount.kind)" :label="`Updating ${mount.kind}`" />
                <Button v-if="mount.attached && mount.attach" variant="text" narrow :aria-label="`Extend ${mount.kind}`" :disabled="!!stale || pending.has(mount.kind)" @click="attach(mount)">Extend</Button>
                <Switch :model-value="pending.get(mount.kind)?.value ?? mount.attached ?? false" :label="`Mount ${mount.kind}`"
                    :disabled="!!stale || !(mount.attached ? mount.detach : mount.attach) || pending.has(mount.kind)" @update:model-value="$event ? attach(mount) : detach(mount)" />
            </template>
        </ListRow>
    </ul>
    <StaleNotice v-if="stale" role="status" :reason="stale" />
</template>

<style scoped>
ul { list-style: none; padding: 0; margin: 0; }
</style>
