// The page makes room for a docked side panel (#200): while any is docked the
// root carries `data-side-panel`, and the page content keeps clear of it
// (base.css). Counted, so one panel closing as the next opens never undocks.
let docked = 0

/** Docks a panel; the returned function undocks it (once). */
export function dockSidePanel(root: HTMLElement = document.documentElement): () => void {
    docked++
    root.setAttribute("data-side-panel", "")
    let done = false
    return () => {
        if (done) return
        done = true
        docked--
        if (docked === 0) root.removeAttribute("data-side-panel")
    }
}
