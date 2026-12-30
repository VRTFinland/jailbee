import type {FrontPageView, MenuSection} from "./protocol"

/** The server's menu section descriptors (`jailbee.web.menu_layout.section_descriptors`):
 * the repository and global menus only; a container menu's tree is its groups. */
export const MENU_SECTIONS: MenuSection[] = [
    {path: "Repository", label: "", icon: "new", kind: "group"},
    {path: "Repository/Create", label: "", icon: "new", kind: "group"},
    {path: "Repository/Configure", label: "", icon: "config", kind: "group"},
    {path: "Repository/Maintenance", label: "", icon: "doctor", kind: "group"},
    {path: "Repository/Base image", label: "", icon: "base-build", kind: "group"},
    {path: "System", label: "System", icon: "stop-all", kind: "group"},
    {path: "Views", label: "", icon: "notifications", kind: "group"},
    {path: "Settings", label: "", icon: "settings", kind: "group"},
]

/** A deliberately out-of-peer-order orchestration snapshot from the web protocol. */
export function orchestrationView(): FrontPageView {
    const base = {agent: null, state: "Running", phase: null,
        depth: 0, orchestrator: false, child_count: 0, child: null}
    return {
        seq: 1, gathered_at: "2026-11-21T12:00:00Z", stale: false, stale_reason: null,
        columns: [{name: "name", header: "NAME"}],
        repos: [{prefix: "alpha", containers: [
            {...base, name: "alpha-orch", short_name: "orch", cells: ["orch"], orchestrator: true, child_count: 2},
            {...base, name: "alpha-task-a", short_name: "task-a", cells: ["task-a"], depth: 1, 
                child: {orchestrator: "alpha-orch", orchestrator_short_name: "orch", state: "working", runner: "codex/opus"}},
            {...base, name: "alpha-task-b", short_name: "task-b", cells: ["task-b"], depth: 1, 
                child: {orchestrator: "alpha-orch", orchestrator_short_name: "orch", state: "done", runner: null}},
        ]}],
    }
}
