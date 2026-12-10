import {flushPromises, mount} from "@vue/test-utils"
import {describe, expect, it, vi} from "vitest"
import {createMemoryHistory} from "vue-router"
import {createAppRouter} from "../router"
import {setToken} from "../api"
import ContainerFilesView from "./ContainerFilesView.vue"

describe("container file browser", () => {
    it("highlights direct citations, leaving drawer citations to the drawer", async () => {
        setToken("session")
        vi.stubGlobal("fetch", vi.fn(async () => Response.json({path: "/a.txt", kind: "text", lines: ["one", "two", "three"]})))
        const router = createAppRouter(createMemoryHistory())
        await router.push("/containers/c/files/a.txt?line=2-3")
        const wrapper = mount(ContainerFilesView, {global: {plugins: [router]}})
        await flushPromises()
        expect(wrapper.findAll("main .file-line.selected")).toHaveLength(2)
        await router.push("/containers/c/files/a.txt?file=%2Fb.txt&line=2")
        await flushPromises()
        expect(wrapper.findAll("main .file-line.selected")).toHaveLength(0)
        wrapper.unmount()
        vi.unstubAllGlobals()
    })

    it("steps a directly opened file by replacing its path and preserves unrelated query", async () => {
        setToken("session")
        vi.stubGlobal("fetch", vi.fn(async input => {
            const url = new URL(String(input), location.origin)
            if (url.pathname.includes("mode")) return Response.json({mode: "dashboard"})
            const path = url.searchParams.get("path")
            return Response.json(path === "/repo" ? {path, kind: "directory", entries: [{name: "a.txt", type: "file"}, {name: "b.txt", type: "file"}], truncated: false} : {path, kind: "text", lines: []})
        }))
        const router = createAppRouter(createMemoryHistory())
        await router.push("/containers/c/files/repo/a.txt?line=2&keep=yes")
        const wrapper = mount(ContainerFilesView, {global: {plugins: [router]}})
        await flushPromises()
        expect(wrapper.text()).toContain("1 / 2")
        await wrapper.get('button[aria-label="Next file"]').trigger("click")
        await flushPromises()
        expect(router.currentRoute.value.path).toBe("/containers/c/files/repo/b.txt")
        expect(router.currentRoute.value.query).toEqual({keep: "yes"})
        wrapper.unmount()
        vi.unstubAllGlobals()
    })

    it("steps on page arrows and swipes but ignores interactive regions", async () => {
        setToken("session")
        vi.stubGlobal("fetch", vi.fn(async input => {
            const url = new URL(String(input), location.origin)
            if (url.pathname.includes("mode")) return Response.json({mode: "dashboard"})
            const path = url.searchParams.get("path")
            return Response.json(path === "/repo" ? {path, kind: "directory", entries: ["a.txt", "b.txt", "c.txt"].map(name => ({name, type: "file"}))} : {path, kind: "text", lines: []})
        }))
        const router = createAppRouter(createMemoryHistory())
        await router.push("/containers/c/files/repo/a.txt")
        const wrapper = mount(ContainerFilesView, {global: {plugins: [router]}, attachTo: document.body})
        await flushPromises()
        const originalPath = '/containers/c/files/repo/a.txt'
        await wrapper.get('button[aria-label="JailBee"]').trigger('click')
        await flushPromises()
        const popup = document.querySelector('[role="dialog"] a')
        expect(popup).not.toBeNull()
        popup!.dispatchEvent(new KeyboardEvent('keydown', {key: 'ArrowRight', bubbles: true}))
        await flushPromises()
        expect(router.currentRoute.value.path).toBe(originalPath)
        await wrapper.get('button[aria-label="JailBee"]').trigger('click')
        await flushPromises()

        const input = document.createElement('input')
        wrapper.get('main').element.appendChild(input)
        input.dispatchEvent(new KeyboardEvent('keydown', {key: 'ArrowRight', bubbles: true}))
        await flushPromises()
        expect(router.currentRoute.value.path).toBe(originalPath)
        input.remove()

        await router.push({query: {file: '/repo/b.txt'}})
        await flushPromises()
        window.dispatchEvent(new KeyboardEvent('keydown', {key: 'ArrowRight'}))
        await flushPromises()
        expect(router.currentRoute.value.path).toBe(originalPath)
        expect(router.currentRoute.value.query.file).toBe('/repo/b.txt')
        await router.replace({query: {}})
        await flushPromises()
        const header = wrapper.get('nav[aria-label="File breadcrumb"]')
        const parent = header.get('a[title="/repo"]')
        ;(parent.element as HTMLElement).focus()
        await parent.trigger('keydown', {key: 'ArrowRight'})
        await flushPromises()
        expect(router.currentRoute.value.path).toBe('/containers/c/files/repo/b.txt')
        expect(document.activeElement).toBe(parent.element)
        wrapper.findComponent({name: 'ContainerFileReader'}).vm.$emit('swipe', 1)
        await flushPromises()
        expect(router.currentRoute.value.path).toBe('/containers/c/files/repo/c.txt')
        wrapper.unmount()
        vi.unstubAllGlobals()
    })

    it("passes the page hidden-files preference to the drawer", async () => {
        setToken("session")
        vi.stubGlobal("fetch", vi.fn(async input => {
            const url = new URL(String(input), location.origin)
            if (url.pathname.includes("mode")) return Response.json({mode: "dashboard"})
            const path = url.searchParams.get("path")
            return Response.json(path === "/repo" ? {path, kind: "directory", entries: [
                ...(url.searchParams.get("show_hidden") === "true" ? [{name: ".first", type: "file"}] : []),
                {name: "a.txt", type: "file"},
            ]} : {path, kind: "text", lines: []})
        }))
        const router = createAppRouter(createMemoryHistory())
        await router.push("/containers/c/files/repo")
        const wrapper = mount(ContainerFilesView, {global: {plugins: [router]}, attachTo: document.body})
        await flushPromises()
        await wrapper.get('button[role="switch"]').trigger('click')
        await flushPromises()
        await wrapper.get('button[aria-label="Open a.txt"]').trigger('click')
        await flushPromises()
        expect(document.querySelector('[role="dialog"]')?.textContent).toContain('2 / 2')
        wrapper.unmount()
        vi.unstubAllGlobals()
    })

    it("opens ancestors of a resolved directory on the page", async () => {
        setToken("session")
        vi.stubGlobal("fetch", vi.fn(async input => String(input).includes("mode")
            ? Response.json({mode: "dashboard"})
            : Response.json({path: "/srv/projects/repo", kind: "directory", size: 0, mtime: 1, total: 0, entries: []})))
        const router = createAppRouter(createMemoryHistory())
        await router.push("/containers/c/files/home/repo")
        const wrapper = mount(ContainerFilesView, {global: {plugins: [router]}})
        await flushPromises()
        const header = wrapper.get('nav[aria-label="File breadcrumb"]')
        const parent = header.get('a[title="/srv/projects"]')
        expect(parent.attributes('href')).toBe('/containers/c/files/srv/projects')
        expect(header.text()).toContain('repo')
        expect(header.find('a[title="repo"]').exists()).toBe(false)
        await parent.trigger("click")
        await flushPromises()
        expect(router.currentRoute.value.path).toBe("/containers/c/files/srv/projects")
        expect(router.currentRoute.value.query.file).toBeUndefined()
        wrapper.unmount()
        vi.unstubAllGlobals()
    })

    it("navigates folders and opens files in the shared drawer URL", async () => {
        setToken("session")
        vi.stubGlobal("fetch", vi.fn(async input => {
            if (String(input).includes("mode")) return Response.json({mode: "dashboard"})
            return Response.json({path: "/home/repo", kind: "directory", size: 0, mtime: 1, total: 2, entries: [
                {name: "docs", type: "directory", size: 0, mtime: 1, symlink_target: null},
                {name: "readme.txt", type: "file", size: 1, mtime: 1, symlink_target: null},
            ]})
        }))
        const router = createAppRouter(createMemoryHistory())
        await router.push("/containers/c/files/home/repo")
        const wrapper = mount(ContainerFilesView, {global: {plugins: [router]}})
        await flushPromises()
        await wrapper.get('button[aria-label="Open readme.txt"]').trigger("click")
        await flushPromises()
        expect(router.currentRoute.value.query.file).toBe("/home/repo/readme.txt")
        wrapper.unmount()
    })
})
