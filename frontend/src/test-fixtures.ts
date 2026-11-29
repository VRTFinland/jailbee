import type {FrontPageView, MenuSection} from "./protocol"

/** The server's menu section descriptors (`jailbee.web.menu_layout.SECTIONS`). */
export const MENU_SECTIONS: MenuSection[] = [
    {path: "Open", label: "", icon: "files", kind: "group"},
    {path: "Git", label: "Git", icon: "git", kind: "group"},
    {path: "PR", label: "Pull request", icon: "pull-request", kind: "group"},
    {path: "Network", label: "Network", icon: "network", kind: "submenu"},
    {path: "More", label: "More", icon: "more", kind: "submenu"},
    {path: "More/Snapshots", label: "Snapshots", icon: "snapshot", kind: "submenu"},
    {path: "More/Services", label: "Services", icon: "service", kind: "submenu"},
    {path: "More/Mounts", label: "Mounts", icon: "mount", kind: "submenu"},
    {path: "More/Orchestration", label: "Orchestration", icon: "orchestration", kind: "submenu"},
    {path: "More/Autostart", label: "Autostart", icon: "autostart", kind: "submenu"},
    {path: "More/Settings", label: "", icon: "settings", kind: "group"},
    {path: "Lifecycle", label: "", icon: "lifecycle", kind: "group"},
    {path: "Repository", label: "", icon: "new", kind: "group"},
    {path: "Repository/Create", label: "", icon: "new", kind: "group"},
    {path: "Repository/Configure", label: "", icon: "config", kind: "group"},
    {path: "Repository/Maintenance", label: "", icon: "doctor", kind: "group"},
    {path: "Repository/Base image", label: "", icon: "base-build", kind: "group"},
    {path: "Containers", label: "Containers", icon: "stop-all", kind: "group"},
    {path: "Views", label: "", icon: "notifications", kind: "group"},
    {path: "Settings", label: "", icon: "settings", kind: "group"},
]

/** A deliberately out-of-peer-order orchestration snapshot from the web protocol. */
export function orchestrationView(): FrontPageView {
    const base = {agent: null, state: "Running", phase: null,
        depth: 0, orchestrator: false, child_count: 0, child: null}
    return {
        seq: 1, gathered_at: "2026-11-21T12:00:00Z",
        columns: [{name: "name", header: "NAME"}],
        repos: [{prefix: "alpha", containers: [
            {...base, name: "alpha-orch", cells: ["orch"], orchestrator: true, child_count: 2},
            {...base, name: "alpha-task-a", cells: ["task-a"], depth: 1, 
                child: {orchestrator: "alpha-orch", orchestrator_short_name: "orch", state: "working", runner: "codex/opus"}},
            {...base, name: "alpha-task-b", cells: ["task-b"], depth: 1, 
                child: {orchestrator: "alpha-orch", orchestrator_short_name: "orch", state: "done", runner: null}},
        ]}],
    }
}
