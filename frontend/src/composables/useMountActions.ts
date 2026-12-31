import {computed, onBeforeUnmount, ref, watch, watchEffect, type Ref} from "vue"
import {useDashboard} from "../dashboard"
import {mountState} from "../components/ui/exceptions"
import type {ActionMenuItem, MountRow} from "../protocol"
import {deadlineMoved, useConfirmedActions, useDeadline} from "./useConfirmedActions"

export interface LiveMount {
    kind: string
    category: "optional" | "unconfigured" | "permanent"
    /** Null: not known. */
    attached: boolean | null
    state: string
    description: string
    path: string
    /** Why nothing, or not everything, can be done about it. */
    reason: string | null
    attach: ActionMenuItem | null
    detach: ActionMenuItem | null
}

/**
 * One container's mounts and what may be done about them. The server's scoped
 * view, read on open, gives the kinds and the permitted actions; the card's
 * live facts give their state, so nothing here claims a change before the
 * state service has seen it.
 */
export function useMountActions(name: () => string, open: Ref<boolean>) {
    const dashboard = useDashboard()
    const rows = ref<MountRow[]>([])
    const loading = ref(false)
    const error = ref<string | null>(null)
    const container = computed(() => dashboard?.state.view?.repos.flatMap(repo => repo.containers).find(row => row.name === name()))
    const facts = computed(() => container.value?.card?.exceptions)
    const live = computed(() => new Map(facts.value?.mounts.map(mount => [mount.kind, mount])))
    const notice = computed(() => {
        if (!container.value) return dashboard?.state.view ? "Container is no longer available." : "Waiting for container state."
        return container.value.state === "Running" ? null : "Container is not running."
    })
    /** Why nothing may be changed although the container itself allows it. */
    const stale = computed(() => dashboard?.staleReason ?? null)
    const actions = useConfirmedActions<boolean>(name, "Mount action failed.")
    const deadline = useDeadline()
    const known = computed(() => facts.value?.mounts_known !== false)

    const mounts = computed<LiveMount[]>(() => rows.value.map(row => {
        const category = row.category ?? "optional"
        const base = {kind: row.kind, category, description: row.description, path: row.path === row.kind ? "" : row.path}
        if (category === "permanent") return {...base, attached: true, attach: null, detach: null, reason: row.mount_reason,
            state: mountState({attached: true, mode: row.mode, seconds_left: null}, {permanent: true, access: facts.value?.mounts_access})}
        const mount = live.value.get(row.kind)
        if (!mount || !known.value) return {...base, attached: null, attach: null, detach: null, state: "", reason: "Mount state unavailable"}
        const {attached} = mount
        return {...base, attached, state: mountState(mount, {access: facts.value?.mounts_access}),
            attach: row.mount, detach: attached ? row.unmount : null,
            reason: attached ? [...new Set([row.mount_reason, row.unmount_reason])].filter(Boolean).join(". ") || null : row.mount_reason}
    }))

    let cancel = () => {}
    function load() {
        cancel()
        error.value = null
        loading.value = true
        cancel = dashboard?.actionView("mounts", name(), reply => {
            loading.value = false
            rows.value = reply.rows as MountRow[]
            error.value = reply.error
        }) ?? (() => {})
    }
    watchEffect(() => { if (dashboard?.state.view && notice.value) actions.clear() })
    watch(name, () => { rows.value = []; actions.clear() })
    // A kind that appears or leaves needs its own actions from the server.
    const kinds = computed<string | undefined>(last => facts.value ? [...live.value.keys()].join("\n") : last)
    watch([open, name, () => dashboard?.state.connected, kinds], ([visible]) => {
        if (visible) load()
        else cancel()
    }, {immediate: true})
    onBeforeUnmount(() => cancel())

    /** Attach a kind, or give an attached one a new time limit: the command asks for the duration. */
    function attach(mount: LiveMount) {
        if (!mount.attach || notice.value || dashboard?.mutationsBlocked) return
        const before = live.value.get(mount.kind)
        const was = deadline(before?.seconds_left)
        void actions.run(mount.kind, {...mount.attach, label: `${before?.attached ? "Extend" : "Mount"} ${mount.kind}`}, {
            value: true,
            confirmed: () => {
                const now = live.value.get(mount.kind)
                return !!now?.attached && (!before?.attached || deadlineMoved(was, deadline(now.seconds_left)))
            },
            // The command asked for the duration itself, so only the time of the reading vouches for it.
            renewed: () => !!live.value.get(mount.kind)?.attached && known.value,
            unconfirmed: before?.attached ? "A new time limit was not confirmed. Showing current state." : "Mount change was not confirmed. Showing current state.",
        })
    }
    function detach(mount: LiveMount) {
        if (!mount.detach || notice.value || dashboard?.mutationsBlocked) return
        void actions.run(mount.kind, mount.detach, {value: false, confirmed: () => live.value.get(mount.kind)?.attached === false,
            unconfirmed: "Mount change was not confirmed. Showing current state."})
    }
    return {mounts, notice, stale, loading, error, pending: actions.pending, failures: actions.failures, attach, detach}
}
