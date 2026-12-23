import {mount, flushPromises} from "@vue/test-utils"
import {afterEach, describe, expect, it, vi} from "vitest"
import ContainerFileReader from "./ContainerFileReader.vue"
import {apiFetch} from "../api"

vi.mock("../api", () => ({apiFetch: vi.fn(async () => ({path: "/a.md", kind: "markdown", size: 8, mtime: 0, text: "one\ntwo", lines: ["one", "two"], html: "<p>one</p>"})), getToken: () => "secret"}))

const originalCreate = URL.createObjectURL
const originalRevoke = URL.revokeObjectURL
const originalPdfViewer = Object.getOwnPropertyDescriptor(navigator, "pdfViewerEnabled")
afterEach(() => {
    vi.restoreAllMocks()
    vi.unstubAllGlobals()
    if (originalPdfViewer) Object.defineProperty(navigator, "pdfViewerEnabled", originalPdfViewer)
    else Reflect.deleteProperty(navigator, "pdfViewerEnabled")
    expect(URL.createObjectURL).toBe(originalCreate)
    expect(URL.revokeObjectURL).toBe(originalRevoke)
    expect(Object.getOwnPropertyDescriptor(navigator, "pdfViewerEnabled")).toEqual(originalPdfViewer)
})

describe("ContainerFileReader", () => {
    it("renders authenticated PDFs inline in supported browsers", async () => {
        vi.mocked(apiFetch).mockResolvedValueOnce({path: "/a.pdf", kind: "pdf"} as never)
        Object.defineProperty(navigator, "pdfViewerEnabled", {value: true, configurable: true})
        const fetchMock = vi.fn().mockResolvedValue(new Response("%PDF-1.4"))
        vi.stubGlobal("fetch", fetchMock)
        const create = vi.spyOn(URL, "createObjectURL").mockReturnValue("blob:pdf")
        vi.spyOn(URL, "revokeObjectURL").mockImplementation(() => {})
        const wrapper = mount(ContainerFileReader, {props: {container: "c", path: "/a.pdf"}})
        await flushPromises()
        expect(wrapper.get("iframe").attributes("src")).toBe("blob:pdf")
        expect(create.mock.calls[0][0]).toBeInstanceOf(Blob)
        expect((create.mock.calls[0][0] as Blob).type).toBe("application/pdf")
        expect(fetchMock.mock.calls[0][0]).toContain("inline=true")
        expect(fetchMock.mock.calls[0][1].headers.Authorization).toBe("Bearer secret")
        wrapper.unmount()
        vi.unstubAllGlobals()
    })
    it("offers open and download when inline PDF viewing is unavailable", async () => {
        vi.mocked(apiFetch).mockResolvedValueOnce({path: "/a.pdf", kind: "pdf"} as never)
        Object.defineProperty(navigator, "pdfViewerEnabled", {value: false, configurable: true})
        vi.stubGlobal("fetch", vi.fn().mockResolvedValue(new Response("%PDF-1.4")))
        const revoke = vi.spyOn(URL, "revokeObjectURL").mockImplementation(() => {})
        vi.spyOn(URL, "createObjectURL").mockReturnValue("blob:pdf")
        const wrapper = mount(ContainerFileReader, {props: {container: "c", path: "/a.pdf"}})
        await flushPromises()
        expect(wrapper.find("iframe").exists()).toBe(false)
        expect(wrapper.get('a[target="_blank"]').attributes("href")).toBe("blob:pdf")
        expect(wrapper.text()).toContain("Download")
        wrapper.unmount()
        expect(revoke).toHaveBeenCalledWith("blob:pdf")
        vi.unstubAllGlobals()
    })
    it("keeps a loading status until the PDF body arrives", async () => {
        vi.mocked(apiFetch).mockResolvedValueOnce({path: "/a.pdf", kind: "pdf"} as never)
        let resolve!: (response: Response) => void
        vi.stubGlobal("fetch", vi.fn(() => new Promise<Response>(done => { resolve = done })))
        vi.spyOn(URL, "createObjectURL").mockReturnValue("blob:pdf")
        vi.spyOn(URL, "revokeObjectURL").mockImplementation(() => {})
        const wrapper = mount(ContainerFileReader, {props: {container: "c", path: "/a.pdf"}})
        await flushPromises()
        try {
            expect(wrapper.get('[role="status"]').text()).toBe("Loading file...")
            resolve(new Response("%PDF-1.4"))
            await flushPromises()
            expect(wrapper.find('[role="status"]').exists()).toBe(false)
        } finally { wrapper.unmount() }
    })
    it("explains when a PDF grows beyond the download limit before its body fetch", async () => {
        vi.mocked(apiFetch).mockResolvedValueOnce({path: "/a.pdf", kind: "pdf"} as never)
        vi.stubGlobal("fetch", vi.fn().mockResolvedValue(Response.json({detail: {code: "too_large"}}, {status: 413})))
        const wrapper = mount(ContainerFileReader, {props: {container: "c", path: "/a.pdf"}})
        await flushPromises()
        try { expect(wrapper.get('[role="alert"]').text()).toContain("exceeds the download size limit") }
        finally { wrapper.unmount() }
    })
    describe("downloads", () => {
        const entry = {path: "/repo/movie.mp4", kind: "binary", size: 3e9, mtime: 0, too_large: true}
        function clicks() {
            const seen: {href: string; download: string}[] = []
            vi.spyOn(HTMLAnchorElement.prototype, "click").mockImplementation(function (this: HTMLAnchorElement) {
                seen.push({href: this.getAttribute("href")!, download: this.download})
            })
            return seen
        }
        async function press(props: Record<string, string>) {
            const wrapper = mount(ContainerFileReader, {props: {container: "c", path: "/link", controls: false, ...props}})
            await flushPromises()
            await wrapper.findAll("button").find(b => b.text() === "Download")!.trigger("click")
            await flushPromises()
            return wrapper
        }
        it.each([
            [{}, "/api/containers/c/files/download-ticket"],
            [{rawBase: "/api/repos/r/sessions/claude/s/attachments"}, "/api/repos/r/sessions/claude/s/attachments/download-ticket"],
        ])("hands a ticket link to the browser and never reads the file %#", async (props, endpoint) => {
            vi.mocked(apiFetch).mockResolvedValueOnce(entry as never).mockResolvedValueOnce({url: "/dl?ticket=t"} as never)
            const fetchMock = vi.fn()
            vi.stubGlobal("fetch", fetchMock)
            const seen = clicks()
            const wrapper = await press(props)
            const [url, options] = vi.mocked(apiFetch).mock.lastCall!
            expect([url, options!.method, JSON.parse(String(options!.body))]).toEqual([endpoint, "POST", {path: "/link"}])
            expect(seen).toEqual([{href: "/dl?ticket=t", download: "movie.mp4"}])
            expect(fetchMock).not.toHaveBeenCalled()
            expect(wrapper.find('[role="alert"]').exists()).toBe(false)
            wrapper.unmount()
        })
        it.each([
            ["too_large", "exceeds the download size limit"], ["not_found", "File not found"],
            ["container_stopped", "Container stopped"], ["transfers_busy", "Too many downloads"],
            ["unknown_size", "does not report its size"], ["other", "Unable to download"],
        ])("explains %s without navigating", async (code, message) => {
            vi.mocked(apiFetch).mockResolvedValueOnce(entry as never)
                .mockRejectedValueOnce(new Error(`API error 400: {"detail":{"code":"${code}"}}`))
            const seen = clicks()
            const wrapper = await press({})
            expect(wrapper.get('[role="alert"]').text()).toContain(message)
            expect(seen).toEqual([])
            wrapper.unmount()
        })
        it("explains a failed download of an HTML file that is being previewed", async () => {
            vi.mocked(apiFetch).mockResolvedValueOnce({...entry, path: "/a.html"} as never)
                .mockRejectedValueOnce(new Error('{"code":"transfers_busy"}'))
            const wrapper = mount(ContainerFileReader, {
                props: {container: "c", path: "/a.html", mode: "preview", controls: false},
                global: {stubs: {ArtifactPreview: {template: '<div class="preview" />'}}},
            })
            await flushPromises()
            await (wrapper.vm as unknown as {download: () => Promise<void>}).download()
            await flushPromises()
            expect(wrapper.get('[role="alert"]').text()).toContain("Too many downloads")
            expect(wrapper.find(".preview").exists()).toBe(true)
            wrapper.unmount()
        })
        it("shows the file again when a retry succeeds", async () => {
            vi.mocked(apiFetch).mockResolvedValueOnce(entry as never)
                .mockRejectedValueOnce(new Error('{"code":"transfers_busy"}')).mockResolvedValueOnce({url: "/dl"} as never)
            const seen = clicks()
            const wrapper = await press({})
            expect(wrapper.find('[role="alert"]').exists()).toBe(true)
            await (wrapper.vm as unknown as {download: () => Promise<void>}).download()
            await flushPromises()
            expect(wrapper.find('[role="alert"]').exists()).toBe(false)
            expect(wrapper.text()).toContain("movie.mp4")
            expect(seen).toHaveLength(1)
            wrapper.unmount()
        })
    })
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
        vi.spyOn(URL, "createObjectURL").mockReturnValue("blob:test")
        vi.spyOn(URL, "revokeObjectURL").mockImplementation(() => {})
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
    it("reveals a cited line in the document viewport", async () => {
        const scroll = vi.spyOn(window, "scrollTo").mockImplementation(() => {})
        vi.spyOn(window, "scrollY", "get").mockReturnValue(120)
        vi.spyOn(window, "innerHeight", "get").mockReturnValue(800)
        const wrapper = mount(ContainerFileReader, {attachTo: document.body, props: {container: "c", path: "/a.md"}})
        await flushPromises()
        await wrapper.findAll("button").find(button => button.attributes("aria-label") === "Source")!.trigger("click")
        vi.spyOn(wrapper.get('[data-line="2"]').element, "getBoundingClientRect").mockReturnValue({top: 1500} as DOMRect)
        await wrapper.setProps({line: "2"})
        await flushPromises()
        expect(scroll).toHaveBeenLastCalledWith(0, 1220)
        wrapper.unmount()
        scroll.mockRestore()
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
