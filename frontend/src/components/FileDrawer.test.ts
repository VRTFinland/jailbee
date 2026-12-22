import {afterEach, beforeEach, describe, expect, it, vi} from "vitest"
import {enableAutoUnmount, flushPromises, mount} from "@vue/test-utils"
import {getByRole, queryByRole} from "@testing-library/dom"
import {createMemoryHistory, createRouter} from "vue-router"
import FileDrawer from "./FileDrawer.vue"
import {updateSettings} from "../settings"

enableAutoUnmount(afterEach)
const mounted: ReturnType<typeof mount>[] = []
async function settle() {
    await flushPromises()
    await new Promise(resolve => setTimeout(resolve, 30))
}
async function render(url = "/session?file=%2Frepo%2Fone.md&line=42-50", attachmentBase?: string) {
    const view = {template: "<div />"}
    const router = createRouter({history: createMemoryHistory(), routes: [
        {path: "/containers/:name/files/:path(.*)*", name: "container-files", component: view},
        {path: "/:pathMatch(.*)*", component: view},
    ]})
    await router.push(url)
    const wrapper = mount(FileDrawer, {props: {container: "alpha-c", attachmentBase}, global: {plugins: [router]}, attachTo: document.body})
    mounted.push(wrapper)
    await settle()
    return {wrapper, router}
}
beforeEach(() => {
    localStorage.removeItem("jailbee.fileDrawerSize")
    vi.stubGlobal("innerWidth", 1280)
    vi.stubGlobal("fetch", vi.fn(async (url: string) => Response.json({path: new URL(url, location.origin).searchParams.get("path"), kind: "text", size: 12, mtime: 0, text: "First file", lines: []})))
})
afterEach(() => {
    mounted.splice(0).forEach(wrapper => wrapper.unmount())
    document.body.innerHTML = ""
    updateSettings({displayProfile: "normal"})
    vi.restoreAllMocks()
    vi.unstubAllGlobals()
})

describe("FileDrawer navigation", () => {
    it("reads a session attachment through its scoped endpoint", async () => {
        const fetchMock = vi.mocked(fetch)
        const {router} = await render("/session?attachment=%2Ftmp%2Fjailbee-uploads%2Fs%2F123-deadbeef-note.txt", "/api/repos/r/sessions/a/s/attachments")
        expect(fetchMock.mock.calls.map(call => String(call[0]))).toEqual([expect.stringContaining("/api/repos/r/sessions/a/s/attachments/entry?path=")])
        const dialog = getByRole(document.body, "dialog", {name: "note.txt"})
        expect(dialog.querySelector(".file-header")?.textContent).toContain("note.txt")
        expect(dialog.querySelector(".file-header")?.textContent).not.toContain("123-deadbeef")
        expect(dialog.querySelector(".file-header")?.textContent).not.toContain("jailbee-uploads")
        expect(getByRole(dialog, "link", {name: "Open in new tab"}).getAttribute("href")).toContain("attachment=")
        getByRole(document.body, "button", {name: "Close dialog"}).click()
        await settle()
        expect(router.currentRoute.value.query.attachment).toBeUndefined()
    })
    it("steps through sibling files without folders or carrying the line", async () => {
        vi.stubGlobal("fetch", vi.fn(async (url: string) => {
            const path = new URL(url, location.origin).searchParams.get("path")
            const data = path === "/repo" ? {path, kind: "directory", entries: [
                {name: "sub", type: "directory"}, {name: "one.md", type: "file"},
                {name: "blocked.md", type: "file", symlink_target: "/unavailable/target.md", navigable: false},
                {name: "pipe", type: "other"}, {name: "two.md", type: "file"},
            ], total: 5} : {path, kind: "text", size: 12, lines: []}
            return new Response(JSON.stringify(data), {headers: {"Content-Type": "application/json"}})
        }))
        const {router} = await render()
        expect(document.body.textContent).toContain("1 / 2")
        expect((getByRole(document.body, "button", {name: "Previous file"}) as HTMLButtonElement).disabled).toBe(true)
        getByRole(document.body, "button", {name: "Next file"}).click()
        await settle()
        expect(router.currentRoute.value.query).toEqual({file: "/repo/two.md"})
        expect((getByRole(document.body, "button", {name: "Next file"}) as HTMLButtonElement).disabled).toBe(true)
    })
    it("keeps stepping controls and focus across a forbidden sibling", async () => {
        let release!: (response: Response) => void
        vi.stubGlobal("fetch", vi.fn(async (url: string) => {
            const path = new URL(url, location.origin).searchParams.get("path")
            if (path === "/repo") return Response.json({path, kind: "directory", entries: ["one.md", "two.md", "three.md"].map(name => ({name, type: "file"}))})
            if (path === "/repo/two.md") return new Promise<Response>(resolve => { release = resolve })
            return Response.json({path, kind: "text", lines: []})
        }))
        const {router} = await render()
        const next = getByRole(document.body, "button", {name: "Next file"}) as HTMLButtonElement
        next.focus()
        next.click()
        await settle()
        expect(getByRole(document.body, "button", {name: "Next file"})).toBe(next)
        expect(document.activeElement).toBe(next)
        release(new Response("forbidden", {status: 403}))
        await settle()
        expect(next.disabled).toBe(false)
        expect(document.body.querySelector('[aria-live="polite"]')?.textContent).toContain("2 / 3")
        next.click()
        await settle()
        expect(router.currentRoute.value.query.file).toBe("/repo/three.md")
        expect(next.disabled).toBe(true)
        expect(document.activeElement).not.toBe(next)
        expect(getByRole(document.body, "dialog").contains(document.activeElement)).toBe(true)
    })

    it("refreshes the sibling listing and marks truncated results", async () => {
        let count = 1
        vi.stubGlobal("fetch", vi.fn(async (url: string) => {
            const path = new URL(url, location.origin).searchParams.get("path")
            return Response.json(path === "/repo" ? {path, kind: "directory", truncated: count > 1, entries: [{name: "one.md", type: "file"}, ...(count > 1 ? [{name: "two.md", type: "file"}] : [])]} : {path, kind: "text", lines: []})
        }))
        await render()
        expect(document.body.textContent).toContain("1 / 1")
        count = 2
        getByRole(document.body, "button", {name: "Refresh file"}).click()
        await settle()
        expect(document.body.textContent).toContain("1 / 2 (partial)")
        expect((getByRole(document.body, "button", {name: "Next file"}) as HTMLButtonElement).disabled).toBe(false)
    })

    it("waits for the routed entry before requesting one sibling listing", async () => {
        let settleEntry!: (response: Response) => void
        const requested: string[] = []
        vi.stubGlobal("fetch", vi.fn(async (url: string) => {
            const path = new URL(url, location.origin).searchParams.get("path")!
            requested.push(path)
            if (requested.length <= 2) return new Promise<Response>(resolve => { settleEntry = resolve })
            return Response.json({path, kind: "directory", entries: [{name: "one.md", type: "file"}]})
        }))
        const {router} = await render("/session?file=/repo/docs")
        expect(requested).toEqual(["/repo/docs"])
        settleEntry(Response.json({path: "/repo/docs", kind: "directory", entries: [{name: "one.md", type: "file"}]}))
        await settle()
        expect(requested).toEqual(["/repo/docs"])
        await router.push({query: {file: "/repo/docs/one.md"}})
        await settle()
        expect(requested).toEqual(["/repo/docs", "/repo/docs/one.md"])
        settleEntry(Response.json({path: "/repo/docs/one.md", kind: "text", lines: []}))
        await settle()
        expect(requested).toEqual(["/repo/docs", "/repo/docs/one.md", "/repo/docs"])
        expect(document.body.textContent).toContain("1 / 1")
    })

    it("updates the position and missing-file status when changing routes in the same folder", async () => {
        const fetch = vi.fn(async (url: string) => {
            const path = new URL(url, location.origin).searchParams.get("path")
            return Response.json(path === "/repo" ? {path, kind: "directory", entries: [
                {name: "one.md", type: "file"}, {name: "two.md", type: "file"},
            ], truncated: true} : {path, kind: "text", lines: []})
        })
        vi.stubGlobal("fetch", fetch)
        const {router} = await render()
        const status = () => document.body.querySelector('[aria-live="polite"]')?.textContent
        expect(status()).toBe("1 / 2 (partial)")
        await router.push({query: {file: "/repo/unlisted.md"}})
        await settle()
        expect(status()).toBe("File not in folder listing.")
        await router.push({query: {file: "/repo/two.md"}})
        await settle()
        expect(status()).toBe("2 / 2 (partial)")
        expect(fetch.mock.calls.filter(([url]) => new URL(url, location.origin).searchParams.get("path") === "/repo")).toHaveLength(1)
    })

    it("explains when sibling navigation fails", async () => {
        vi.stubGlobal("fetch", vi.fn(async (url: string) => {
            const path = new URL(url, location.origin).searchParams.get("path")
            return path === "/repo" ? new Response("error", {status: 500}) : Response.json({path, kind: "text", lines: []})
        }))
        await render()
        expect(document.body.textContent).toContain("File navigation unavailable")
        expect((getByRole(document.body, "button", {name: "Next file"}) as HTMLButtonElement).disabled).toBe(true)
    })

    it("links to the directory that listed a symlink, not the target's directory", async () => {
        const fetch = vi.fn(async (url: string) => {
            const path = new URL(url, location.origin).searchParams.get("path")
            if (path === "/repo/docs") return Response.json({path, kind: "directory", entries: [
                {name: "alias.md", type: "file", symlink_target: "/srv/target.md", navigable: true},
                {name: "next.md", type: "file", navigable: true},
            ]})
            if (path === "/repo/docs/alias.md") return Response.json({path: "/srv/target.md", kind: "text", lines: ["Target contents"]})
            return Response.json({path, kind: "text", lines: []})
        })
        vi.stubGlobal("fetch", fetch)
        await render("/session?file=/repo/docs/alias.md")
        expect(document.body.textContent).toContain("Target contents")
        expect(document.body.textContent).toContain("1 / 2")
        const header = getByRole(document.body, "navigation", {name: "File breadcrumb"})
        expect(getByRole(header, "link").getAttribute("href")).toBe("/containers/alpha-c/files/repo/docs")
        expect(header.textContent).toContain("alias.md")
    })

    it("steps between files directly in the container user's home", async () => {
        const fetch = vi.fn(async (url: string) => {
            const path = new URL(url, location.origin).searchParams.get("path")
            if (path === "~/") return Response.json({path: "/home/dev", kind: "directory", entries: [
                {name: "first.txt", type: "file"}, {name: "second.txt", type: "file"},
            ]})
            if (path === "~") return new Response("invalid path", {status: 422})
            return Response.json({path: path?.replace("~", "/home/dev"), kind: "text", lines: []})
        })
        vi.stubGlobal("fetch", fetch)
        const {router} = await render("/session?file=~/first.txt")
        expect(fetch.mock.calls.map(([url]) => new URL(url, location.origin).searchParams.get("path"))).toEqual(["~/first.txt", "~/"])
        expect(document.body.textContent).toContain("1 / 2")
        getByRole(document.body, "button", {name: "Next file"}).click()
        await settle()
        expect(router.currentRoute.value.query.file).toBe("~/second.txt")
    })

    it("steps away from a deep link whose first read fails", async () => {
        let rejectEntry!: (response: Response) => void
        const requested: string[] = []
        vi.stubGlobal("fetch", vi.fn(async (url: string) => {
            const path = new URL(url, location.origin).searchParams.get("path")!
            requested.push(path)
            if (path === "/repo/one.md") return new Promise<Response>(resolve => { rejectEntry = resolve })
            if (path === "/repo") return Response.json({path, kind: "directory", entries: [
                {name: "one.md", type: "file"}, {name: "two.md", type: "file"},
            ]})
            return Response.json({path, kind: "text", lines: ["Second file"]})
        }))
        const {router} = await render()
        expect(requested).toEqual(["/repo/one.md"])
        rejectEntry(Response.json({detail: {code: "read_error"}}, {status: 502}))
        await settle()
        expect(getByRole(document.body, "alert").textContent).toBe("Unable to read this file.")
        expect(requested).toEqual(["/repo/one.md", "/repo"])
        expect(document.body.textContent).toContain("1 / 2")
        getByRole(document.body, "button", {name: "Next file"}).click()
        await settle()
        expect(router.currentRoute.value.query.file).toBe("/repo/two.md")
        expect(document.body.textContent).toContain("Second file")
    })

    it("steps from a home-relative symlink in its listed folder, not the target's folder", async () => {
        const fetch = vi.fn(async (url: string) => {
            const path = new URL(url, location.origin).searchParams.get("path")
            return Response.json(path === "~/docs" ? {path: "/home/dev/docs", kind: "directory", entries: [
                {name: "first.txt", type: "file", symlink_target: "/srv/target.txt", navigable: true},
                {name: "second.txt", type: "file"},
            ]} : {path: path === "~/docs/first.txt" ? "/srv/target.txt" : "/home/dev/docs/second.txt", kind: "text", lines: []})
        })
        vi.stubGlobal("fetch", fetch)
        const {router} = await render("/session?file=~/docs/first.txt")
        const header = getByRole(document.body, "navigation", {name: "File breadcrumb"})
        expect(getByRole(header, "link", {name: "docs"}).getAttribute("href")).toBe("/containers/alpha-c/files/~/docs?home=1")
        getByRole(document.body, "button", {name: "Next file"}).click()
        await settle()
        expect(router.currentRoute.value.query.file).toBe("~/docs/second.txt")
        expect(document.body.textContent).toContain("2 / 2")
        expect(fetch.mock.calls.map(([url]) => new URL(url, location.origin).searchParams.get("path"))).toEqual([
            "~/docs/first.txt", "~/docs", "~/docs/second.txt",
        ])
    })

    it("steps through hidden files only after enabling them in its folder listing", async () => {
        vi.stubGlobal("fetch", vi.fn(async (url: string) => {
            const query = new URL(url, location.origin).searchParams
            const path = query.get("path")
            return Response.json(path === "/repo" ? {path, kind: "directory", entries: [
                ...(query.get("show_hidden") === "true" ? [{name: ".first", type: "file"}] : []),
                {name: "one.md", type: "file"}, {name: "two.md", type: "file"},
            ], total: 3} : {path, kind: "text", lines: []})
        }))
        const {wrapper, router} = await render("/session?file=/repo/one.md")
        expect(document.body.textContent).toContain("1 / 2")
        expect((getByRole(document.body, "button", {name: "Previous file"}) as HTMLButtonElement).disabled).toBe(true)
        await router.push({query: {file: "/repo"}})
        await settle()
        await wrapper.setProps({hidden: false})
        getByRole(document.body, "switch", {name: "Show hidden files"}).click()
        await settle()
        getByRole(document.body, "link", {name: "Open one.md"}).click()
        await settle()
        expect(document.body.textContent).toContain("2 / 3")
        getByRole(document.body, "button", {name: "Previous file"}).click()
        await settle()
        expect(router.currentRoute.value.query.file).toBe("/repo/.first")
    })

    it("follows a Markdown link to a sibling file inside the drawer", async () => {
        vi.stubGlobal("fetch", vi.fn(async (url: string) => new Response(JSON.stringify(url.includes("sibling.md")
            ? {path: "/repo/sibling.md", kind: "markdown", size: 7, mtime: 0, html: "<p>Sibling document</p>"}
            : {path: "/repo/readme.md", kind: "markdown", size: 8, mtime: 0, html: '<p><a href="#" data-container-file="/repo/sibling.md">Sibling</a></p>'}),
        {headers: {"Content-Type": "application/json"}})))
        const {router} = await render("/session?file=%2Frepo%2Freadme.md")
        getByRole(document.body, "link", {name: "Sibling"}).click()
        await settle()
        expect(router.currentRoute.value.query.file).toBe("/repo/sibling.md")
        expect(getByRole(document.body, "dialog", {name: "/repo/sibling.md"}).textContent).toContain("Sibling document")
    })

    it("restores a minimized drawer for a new link, and Back/Forward walk files before closing", async () => {
        const {router} = await render("/session?keep=yes")
        await router.push({query: {keep: "yes", file: "/repo/one.md", line: "42"}})
        await settle()
        getByRole(document.body, "button", {name: "Minimize dialog"}).click()
        await settle()
        expect(getByRole(document.body, "dialog").getAttribute("aria-modal")).toBeNull()
        await router.push({query: {keep: "yes", file: "/repo/two.md"}})
        await settle()
        // The restored desktop panel is docked: it never traps the page behind it.
        expect(getByRole(document.body, "dialog").getAttribute("aria-modal")).toBeNull()
        expect(getByRole(document.body, "dialog").getAttribute("data-size")).toBe("normal")
        expect(getByRole(document.body, "dialog").getAttribute("aria-labelledby")).toBeTruthy()
        router.back()
        await settle()
        expect(getByRole(document.body, "dialog", {name: "/repo/one.md"}).textContent).toContain("42")
        router.back()
        await settle()
        expect(queryByRole(document.body, "dialog")).toBeNull()
        expect(router.currentRoute.value.query).toEqual({keep: "yes"})
        router.forward()
        await settle()
        expect(getByRole(document.body, "dialog", {name: "/repo/one.md"})).toBeTruthy()
    })

    it("docks without a scrim at normal size and is modal when maximized", async () => {
        const {router} = await render("/session")
        await router.push({query: {file: "/repo/one.md"}})
        await settle()
        const panel = () => getByRole(document.body, "dialog")
        expect(panel().getAttribute("data-docked")).toBe("true")
        expect(panel().getAttribute("aria-modal")).toBeNull()
        expect(document.body.querySelector(".ui-dialog-scrim")).toBeNull()
        getByRole(document.body, "button", {name: "Maximize dialog"}).click()
        await settle()
        expect(panel().getAttribute("data-docked")).toBeNull()
        expect(panel().getAttribute("aria-modal")).toBe("true")
        expect(document.body.querySelector(".ui-dialog-scrim")).not.toBeNull()
    })

    it("remembers expanded size but never persists minimization", async () => {
        const {wrapper} = await render()
        getByRole(document.body, "button", {name: "Maximize dialog"}).click()
        await settle()
        expect(localStorage.getItem("jailbee.fileDrawerSize")).toBe("maximized")
        getByRole(document.body, "button", {name: "Minimize dialog"}).click()
        await settle()
        expect(localStorage.getItem("jailbee.fileDrawerSize")).toBe("maximized")
        wrapper.unmount()
        await render()
        expect(getByRole(document.body, "dialog").getAttribute("data-size")).toBe("maximized")
    })

    it("preserves the desktop size across phone resize and reload", async () => {
        localStorage.setItem("jailbee.fileDrawerSize", "normal")
        const {wrapper} = await render()
        vi.stubGlobal("innerWidth", 390)
        window.dispatchEvent(new Event("resize"))
        await settle()
        expect(getByRole(document.body, "dialog").getAttribute("data-size")).toBe("maximized")
        expect(localStorage.getItem("jailbee.fileDrawerSize")).toBe("normal")
        vi.stubGlobal("innerWidth", 1280)
        window.dispatchEvent(new Event("resize"))
        await settle()
        expect(getByRole(document.body, "dialog").getAttribute("data-size")).toBe("normal")
        wrapper.unmount()
        await render()
        expect(getByRole(document.body, "dialog").getAttribute("data-size")).toBe("normal")
    })

    it("restores desktop preference when resized while minimized on a phone", async () => {
        localStorage.setItem("jailbee.fileDrawerSize", "normal")
        await render()
        vi.stubGlobal("innerWidth", 390)
        window.dispatchEvent(new Event("resize"))
        await settle()
        getByRole(document.body, "button", {name: "Minimize dialog"}).click()
        await settle()
        vi.stubGlobal("innerWidth", 1280)
        window.dispatchEvent(new Event("resize"))
        await settle()
        getByRole(document.body, "button", {name: "Restore dialog"}).click()
        await settle()
        expect(getByRole(document.body, "dialog").getAttribute("data-size")).toBe("normal")
        expect(localStorage.getItem("jailbee.fileDrawerSize")).toBe("normal")
    })

    it("opens a maximized phone sheet even when desktop preference is normal", async () => {
        vi.stubGlobal("innerWidth", 390)
        localStorage.setItem("jailbee.fileDrawerSize", "normal")
        await render()
        const dialog = getByRole(document.body, "dialog")
        expect(dialog.getAttribute("data-placement")).toBe("sheet")
        expect(dialog.getAttribute("data-size")).toBe("maximized")
    })

    it("closes an unattributed deep link with a clear error rather than requesting a container", async () => {
        const {wrapper} = await render()
        await wrapper.setProps({container: ""})
        await settle()
        expect(getByRole(document.body, "alert").textContent).toBe("This session has no attributed container.")
    })

    it("keeps working when browser storage is blocked", async () => {
        vi.spyOn(Storage.prototype, "getItem").mockImplementation(() => { throw new Error("blocked") })
        vi.spyOn(Storage.prototype, "setItem").mockImplementation(() => { throw new Error("blocked") })
        await render()
        getByRole(document.body, "button", {name: "Maximize dialog"}).click()
        await settle()
        expect(getByRole(document.body, "dialog").getAttribute("data-size")).toBe("maximized")
    })

    it("turns e-ink pages inside the drawer without bubbling transcript scroll keys", async () => {
        updateSettings({displayProfile: "eink"})
        await render()
        const dialog = getByRole(document.body, "dialog")
        Object.defineProperties(dialog, {clientHeight: {value: 500}, scrollHeight: {value: 2000}})
        vi.spyOn(dialog, "getBoundingClientRect").mockReturnValue({top: 0, bottom: 500, height: 500, left: 0, right: 600} as DOMRect)
        updateSettings({pageStep: 50})
        dialog.dispatchEvent(new KeyboardEvent("keydown", {key: "m", bubbles: true, cancelable: true}))
        expect(dialog.scrollTop).toBe(250)
        dialog.dispatchEvent(new KeyboardEvent("keydown", {key: "PageUp", bubbles: true, cancelable: true}))
        expect(dialog.scrollTop).toBe(0)
        getByRole(dialog, "button", {name: "Next file page"}).click()
        expect(dialog.scrollTop).toBe(250)
        getByRole(dialog, "button", {name: "Previous file page"}).click()
        expect(dialog.scrollTop).toBe(0)
    })

    it("navigates breadcrumbs as file history and closes without losing unrelated query parameters", async () => {
        const {router} = await render("/session?keep=yes&file=%2Frepo%2Fdocs%2Fone.md&line=7")
        const breadcrumb = getByRole(document.body, "navigation", {name: "File breadcrumb"})
        expect(breadcrumb.textContent).toContain("docs")
        expect(breadcrumb.textContent?.match(/one\.md/g)).toHaveLength(1)
        getByRole(breadcrumb, "link", {name: "docs"}).click()
        await settle()
        expect(router.currentRoute.value.query).toEqual({keep: "yes", file: "/repo/docs"})
        router.back()
        await settle()
        expect(router.currentRoute.value.query.line).toBe("7")
        getByRole(document.body, "button", {name: "Close dialog"}).click()
        await settle()
        expect(queryByRole(document.body, "dialog")).toBeNull()
        expect(router.currentRoute.value.query).toEqual({keep: "yes"})
    })

    it("uses reader metadata and public controls to refresh and switch Markdown source", async () => {
        let revision = 0
        vi.stubGlobal("fetch", vi.fn(async (url: string) => new Response(JSON.stringify(new URL(url, location.origin).searchParams.get("path") === "/repo" ? {path: "/repo", kind: "directory", entries: []} : {path: "/repo/one.md", kind: "markdown", size: 12, mtime: 0, html: `<h1>Revision ${++revision}</h1>`, lines: ["# Markdown source"]}), {headers: {"Content-Type": "application/json"}})))
        await render("/session?file=%2Frepo%2Fone.md")
        expect(getByRole(document.body, "heading", {name: "Revision 1"})).toBeTruthy()
        getByRole(document.body, "button", {name: "Source"}).click()
        await settle()
        expect(queryByRole(document.body, "heading", {name: "Revision 1"})).toBeNull()
        expect(document.body.textContent).toContain("# Markdown source")
        getByRole(document.body, "button", {name: "Rendered"}).click()
        getByRole(document.body, "button", {name: "Refresh file"}).click()
        await settle()
        expect(getByRole(document.body, "heading", {name: "Revision 2"})).toBeTruthy()
    })

    it("keeps the reader mounted, scrolled, in Source mode and focused across maximize and restore", async () => {
        const fetch = vi.fn(async () => new Response(JSON.stringify({path: "/repo/one.md", kind: "markdown", size: 12, mtime: 0, html: "<h1>Rendered heading</h1>", lines: ["# Markdown source"]}), {headers: {"Content-Type": "application/json"}}))
        vi.stubGlobal("fetch", fetch)
        await render("/session?file=%2Frepo%2Fone.md")
        getByRole(document.body, "button", {name: "Source"}).click()
        await settle()
        const panel = getByRole(document.body, "dialog")
        panel.scrollTop = 120
        const fetches = fetch.mock.calls.length
        const maximize = getByRole(document.body, "button", {name: "Maximize dialog"})
        maximize.focus()
        maximize.click()
        await settle()
        expect(getByRole(document.body, "dialog")).toBe(panel)
        expect(panel.getAttribute("aria-modal")).toBe("true")
        expect(panel.scrollTop).toBe(120)
        expect(getByRole(document.body, "button", {name: "Source"}).getAttribute("aria-pressed")).toBe("true")
        expect(document.activeElement?.getAttribute("aria-label")).toBe("Restore dialog size")
        getByRole(document.body, "button", {name: "Restore dialog size"}).click()
        await settle()
        expect(getByRole(document.body, "dialog")).toBe(panel)
        expect(panel.getAttribute("aria-modal")).toBeNull()
        expect(panel.scrollTop).toBe(120)
        expect(document.body.textContent).toContain("# Markdown source")
        expect(document.activeElement?.getAttribute("aria-label")).toBe("Maximize dialog")
        expect(fetch.mock.calls.length).toBe(fetches)
    })

    it("opens a deep-linked file and line without changing its session route", async () => {
        const {router} = await render()
        const dialog = getByRole(document.body, "dialog", {name: "/repo/one.md"})
        expect(dialog.getAttribute("data-size")).toBe("normal")
        expect(dialog.textContent).toContain("42-50")
        expect(router.currentRoute.value.path).toBe("/session")
        expect(router.currentRoute.value.query.line).toBe("42-50")
    })
})
