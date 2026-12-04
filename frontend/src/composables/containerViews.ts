// Container menu items that open a browser view (Files, Sessions) instead of
// running a command. The server sends them with a `view`; every surface that
// shows the container menu opens them here, never through `runMenuItem`.
import {useRouter} from "vue-router"
import {useDashboard} from "../dashboard"
import type {ActionMenuItem} from "../protocol"

export function useContainerViews() {
    const router = useRouter()
    const dashboard = useDashboard()
    /** Opens `item`'s view for container `name`; false when it is not a view item. */
    function openView(name: string, item: ActionMenuItem): boolean {
        if (item.view === "sessions") {
            void router.push({name: "container", params: {name}})
            return true
        }
        if (item.view !== "files") return false
        const root = dashboard?.state.fileRoots?.find(entry => entry.name === name)
        if (!item.disabled && root?.path) void router.push({name: "container-files", params: {name, path: root.path.split("/").filter(Boolean)}})
        else if (dashboard) dashboard.state.actionNotice = item.reason || 'Files are unavailable; refresh and try again.'
        return true
    }
    return {openView}
}
