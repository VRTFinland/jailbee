import {mount, flushPromises} from "@vue/test-utils"
import {describe, expect, it, vi} from "vitest"
import ContainerFileReader from "./ContainerFileReader.vue"
import {apiFetch} from "../api"

vi.mock("../api", () => ({apiFetch: vi.fn(async () => ({path: "/a.md", kind: "markdown", size: 8, mtime: 0, text: "one\ntwo", lines: ["one", "two"], html: "<p>one</p>"})), getToken: () => "secret"}))

describe("ContainerFileReader", () => {
    it("scopes syntax-highlighted source to the highlighting stylesheet", async () => {
        vi.mocked(apiFetch).mockResolvedValueOnce({path: "/app.vue", kind: "text", lines: ['<span class="nt">template</span>']} as never)
        const wrapper = mount(ContainerFileReader, {props: {container: "c", path: "/app.vue"}})
        await flushPromises()
        expect(wrapper.get(".highlight .nt").text()).toBe("template")
        wrapper.unmount()
    })
    it("loads local markdown images through authenticated raw requests", async () => {
        vi.mocked(apiFetch).mockResolvedValueOnce({path: "/a.md", kind: "markdown", html: '<p><img alt="diagram" data-container-image="/diagram.png"><a href="https://example.com/image.png">remote</a></p>'} as never)
        const fetchMock = vi.fn().mockResolvedValue({ok: true, headers: new Headers({"Content-Type": "image/png"}), blob: async () => new Blob(["png"], {type: "image/png"})})
        vi.stubGlobal("fetch", fetchMock)
        vi.stubGlobal("URL", Object.assign(URL, {createObjectURL: vi.fn(() => "blob:test"), revokeObjectURL: vi.fn()}))
        const wrapper = mount(ContainerFileReader, {props: {container: "c", path: "/a.md"}})
        await flushPromises()
        expect(wrapper.get('img[alt="diagram"]').attributes("src")).toBe("blob:test")
        expect(fetchMock).toHaveBeenCalledTimes(1)
        expect(apiFetch).toHaveBeenCalledTimes(1)
        expect(wrapper.get('a[href="https://example.com/image.png"]').text()).toBe("remote")
        expect(fetchMock.mock.calls[0][0]).toContain("path=%2Fdiagram.png")
        expect(fetchMock.mock.calls[0][0]).not.toContain("secret")
        expect(fetchMock.mock.calls[0][1].headers.Authorization).toBe("Bearer secret")
        wrapper.unmount()
        vi.unstubAllGlobals()
    })
    it("keeps the document and links a missing image", async () => {
        vi.mocked(apiFetch).mockResolvedValueOnce({path: "/a.md", kind: "markdown", html: '<p>Text <img alt="missing" data-container-image="/missing.png"></p>'} as never)
        vi.stubGlobal("fetch", vi.fn().mockResolvedValue(new Response("not an image", {headers: {"Content-Type": "text/html"}})))
        const wrapper = mount(ContainerFileReader, {props: {container: "c", path: "/a.md"}})
        await flushPromises()
        expect(wrapper.text()).toContain("Text")
        const link = wrapper.get('a[data-container-file="/missing.png"]')
        expect(link.text()).toBe("missing")
        expect(link.attributes("href")).toBe("/#/containers/c/files?file=%2Fmissing.png")
        await link.trigger("click", {ctrlKey: true})
        await link.trigger("click", {metaKey: true})
        expect(wrapper.emitted("navigate")).toBeUndefined()
        await link.trigger("click")
        expect(wrapper.emitted("navigate")?.[0][0]).toBe("/missing.png")
    })
    it("keeps hidden files controlled through directory reloads on and off", async () => {
        vi.mocked(apiFetch).mockImplementation(async (url) => {
            const hidden = String(url).includes("show_hidden=true")
            return {path: "/repo", kind: "directory", size: 0, mtime: 0, total: hidden ? 2 : 1, truncated: false,
                entries: (hidden ? [".hidden", "visible"] : ["visible"]).map(name => ({name, type: "file", size: 0, mtime: 0, symlink_target: null}))} as never
        })
        const wrapper = mount(ContainerFileReader, {props: {container: "c", path: "/repo"}})
        await flushPromises()
        expect(wrapper.text()).not.toContain(".hidden")
        await wrapper.get('[role="switch"]').trigger("click")
        await flushPromises()
        expect(wrapper.text()).toContain(".hidden")
        expect(wrapper.get('[role="switch"]').attributes("aria-checked")).toBe("true")
        await wrapper.get('[role="switch"]').trigger("click")
        await flushPromises()
        expect(wrapper.text()).not.toContain(".hidden")
        expect(wrapper.get('[role="switch"]').attributes("aria-checked")).toBe("false")
        wrapper.unmount()
        vi.mocked(apiFetch).mockImplementation(async () => ({path: "/a.md", kind: "markdown", size: 8, mtime: 0, text: "one\ntwo", lines: ["one", "two"], html: "<p>one</p>"}) as never)
    })
    it("centers a cited line using local scroll coordinates at 90% zoom", async () => {
        const scroller = document.createElement("div")
        document.body.appendChild(scroller)
        const wrapper = mount(ContainerFileReader, {attachTo: scroller, props: {container: "c", path: "/a.md"}})
        await flushPromises()
        await wrapper.findAll("button").find(button => button.attributes("aria-label") === "Source")!.trigger("click")
        const line = wrapper.get('[data-line="2"]').element as HTMLElement
        Object.defineProperty(scroller, "scrollHeight", {value: 2000})
        Object.defineProperty(scroller, "clientHeight", {value: 400})
        vi.spyOn(scroller, "getBoundingClientRect").mockReturnValue({top: 100} as DOMRect)
        vi.spyOn(line, "getBoundingClientRect").mockReturnValue({top: 1000} as DOMRect)
        document.documentElement.style.zoom = "0.9"
        try {
            await wrapper.setProps({line: "2"})
            await flushPromises()
            expect(scroller.scrollTop).toBe(800)
        } finally {
            document.documentElement.style.zoom = ""
            wrapper.unmount()
            scroller.remove()
        }
    })
    it("keeps cited source lines individually addressable across a range", async () => {
        vi.mocked(apiFetch).mockResolvedValueOnce({path: "/a.txt", kind: "text", lines: ["first", "long line", "last"]} as never)
        const wrapper = mount(ContainerFileReader, {props: {container: "c", path: "/a.txt", line: "2-3"}})
        await flushPromises()
        expect(wrapper.get('[data-line="1"]').classes()).not.toContain("selected")
        expect(wrapper.get('[data-line="2"]').classes()).toContain("selected")
        expect(wrapper.get('[data-line="3"]').classes()).toContain("selected")
        expect(wrapper.get('[data-line="2"] code').text()).toBe("long line")
        wrapper.unmount()
    })
    it("opens a cited markdown line in source and highlights it", async () => {
        const wrapper = mount(ContainerFileReader, {props: {container: "c", path: "/a.md", line: "2"}})
        await flushPromises()
        expect(wrapper.text()).toContain("two")
        expect(wrapper.find('[data-line="2"]').classes()).toContain("selected")
        expect(wrapper.find('button[aria-label="Rendered"]').exists()).toBe(true)
        await wrapper.findAll("button").find(button => button.attributes("aria-label") === "Rendered")!.trigger("click")
        expect(wrapper.find(".markdown").text()).toBe("one")
        await wrapper.findAll("button").find(button => button.attributes("aria-label") === "Source")!.trigger("click")
        expect(wrapper.find('[data-line="2"]').classes()).toContain("selected")
    })
})
