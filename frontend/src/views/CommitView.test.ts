import {enableAutoUnmount, flushPromises, mount} from "@vue/test-utils"
import {afterEach, describe, expect, it, vi} from "vitest"
import {createMemoryHistory, createRouter} from "vue-router"
import CommitView from "./CommitView.vue"

enableAutoUnmount(afterEach)
afterEach(() => vi.unstubAllGlobals())

describe("commit view", () => {
    async function render(response: Response) {
        vi.stubGlobal("fetch", vi.fn(async () => response))
        const router = createRouter({history: createMemoryHistory(), routes: [
            {path: "/containers/:name/commits/:rev", component: CommitView},
        ]})
        await router.push("/containers/c/commits/abcd")
        const wrapper = mount(CommitView, {global: {plugins: [router], stubs: {TitleBar: true, FileDrawer: true}}})
        await flushPromises()
        return wrapper
    }

    it("shows commit metadata, file links and highlighted diffs", async () => {
        const wrapper = await render(Response.json({sha: "abcdef", subject: "Fix it", message: "Fix it\n\nDetails", author: "Tester", time: "today", repo: "/repo", files: [
            {path: "a.py", status: "M", added: 2, removed: 1, binary: false, diff_html: "<pre>+new</pre>"},
        ]}))
        expect(wrapper.text()).toContain("Fix it")
        expect(wrapper.text()).toContain("Details")
        expect(wrapper.text()).toContain("Tester")
        expect(wrapper.text()).toContain("+2")
        expect(wrapper.html()).toContain("<pre>+new</pre>")
        expect(wrapper.get("a").attributes("href")).toContain("file=%2Frepo%2Fa.py")
    })

    it("lists range commits with drill-in links before the combined diff", async () => {
        const wrapper = await render(Response.json({sha: "abcdef", subject: "Latest", message: "Latest", author: "Tester", time: "today", repo: "/repo", range: "base..HEAD", commits: [
            {sha: "abcdef123456", subject: "First change", author: "Alice", time: "yesterday"},
        ], files: [{path: "a.py", status: "M", added: 1, removed: 1, binary: false, diff_html: "<pre>combined</pre>"}]}))
        expect(wrapper.text()).toContain("base..HEAD")
        const link = wrapper.findAll("a").find(a => a.text().includes("First change"))!
        expect(link.attributes("href")).toBe("/#/containers/c/commits/abcdef123456?directory=%2Frepo")
        expect(link.text()).toContain("abcdef1")
        expect(wrapper.text()).toContain("Alice")
        expect(wrapper.text().indexOf("First change")).toBeLessThan(wrapper.text().indexOf("combined"))
    })

    it("fetches deferred diffs only on demand, collapses and reuses them", async () => {
        const data = {sha: "abcdef", subject: "Large", message: "Large", author: "Tester", time: "today", repo: "/repo", files: [
            {path: "large.txt", status: "M", added: 10000, removed: 1, binary: false, deferred: true, diff_html: ""},
            {path: "image.png", status: "A", added: null, removed: null, binary: true, deferred: false, diff_html: ""},
        ]}
        const wrapper = await render(Response.json(data))
        const fetcher = vi.mocked(fetch)
        expect(fetcher).toHaveBeenCalledTimes(1)
        expect(wrapper.text()).toContain("Binary file")
        fetcher.mockResolvedValueOnce(Response.json({...data, files: [{...data.files[0], deferred: false, diff_html: "<pre>+deferred content</pre>"}]}))
        await wrapper.get('button[aria-expanded="false"]').trigger("click")
        await flushPromises()
        expect(String(fetcher.mock.calls[1]![0])).toContain("file=large.txt")
        expect(wrapper.text()).toContain("+deferred content")
        await wrapper.get('button[aria-expanded="true"]').trigger("click")
        expect(wrapper.text()).not.toContain("+deferred content")
        await wrapper.get('button[aria-expanded="false"]').trigger("click")
        expect(wrapper.text()).toContain("+deferred content")
        expect(fetcher).toHaveBeenCalledTimes(2)
    })

    it("ignores a stale commit and a deferred diff after navigating", async () => {
        let resolveOld!: (response: Response) => void
        let resolveDiff!: (response: Response) => void
        const sample = {sha: "a".repeat(40), subject: "First", message: "First", author: "Tester", time: "today", repo: "/repo", files: [
            {path: "large.txt", status: "M", added: 10000, removed: 1, binary: false, deferred: true, diff_html: ""},
        ]}
        const fetcher = vi.fn()
            .mockImplementationOnce(() => new Promise<Response>(resolve => {resolveOld = resolve}))
            .mockResolvedValueOnce(Response.json(sample))
            .mockImplementationOnce(() => new Promise<Response>(resolve => {resolveDiff = resolve}))
            .mockResolvedValueOnce(Response.json({...sample, sha: "b".repeat(40), subject: "Newest", files: []}))
        vi.stubGlobal("fetch", fetcher)
        const router = createRouter({history: createMemoryHistory(), routes: [{path: "/containers/:name/commits/:rev", component: CommitView}]})
        await router.push("/containers/c/commits/oldref")
        const wrapper = mount(CommitView, {global: {plugins: [router], stubs: {TitleBar: true, FileDrawer: true}}})
        await router.push("/containers/c/commits/first?directory=%2Frepo%2Fone")
        await flushPromises()
        resolveOld(Response.json({...sample, subject: "Stale commit"}))
        await flushPromises()
        expect(wrapper.text()).toContain("First")
        expect(wrapper.text()).not.toContain("Stale commit")
        await wrapper.get('button[aria-expanded="false"]').trigger("click")
        expect(String(fetcher.mock.calls[2]![0])).toContain(`rev=${"a".repeat(40)}`)
        await router.push("/containers/c/commits/first?directory=%2Frepo%2Ftwo")
        await flushPromises()
        resolveDiff(Response.json({...sample, files: [{...sample.files[0], deferred: false, diff_html: "<pre>stale patch</pre>"}]}))
        await flushPromises()
        expect(wrapper.text()).toContain("Newest")
        expect(wrapper.text()).not.toContain("stale patch")
    })

    it("keeps failed deferred diffs collapsed and retryable", async () => {
        const wrapper = await render(Response.json({sha: "abcdef", subject: "Large", message: "Large", author: "Tester", time: "today", repo: "/repo", files: [
            {path: "huge.txt", status: "A", added: 10000, removed: 0, binary: false, deferred: true, diff_html: ""},
        ]}))
        vi.mocked(fetch).mockResolvedValueOnce(new Response("", {status: 413}))
        await wrapper.get('button[aria-expanded="false"]').trigger("click")
        await flushPromises()
        expect(wrapper.get('[role="alert"]').text()).toContain("download limit")
        expect(wrapper.get('button[aria-expanded="false"]').attributes("disabled")).toBeUndefined()
    })

    it("retains repository context on load, deferred fetch and same-ref navigation", async () => {
        const sample = {sha: "a".repeat(40), subject: "Nested", message: "Nested", author: "Tester", time: "today", repo: "/outer/nested", range: "base..main", commits: [
            {sha: "b".repeat(40), subject: "Nested change", author: "Tester", time: "today"},
        ], files: [{path: "large.txt", status: "M", added: 10, removed: 1, binary: false, deferred: true, diff_html: ""}]}
        const fetcher = vi.fn()
            .mockResolvedValueOnce(Response.json(sample))
            .mockResolvedValueOnce(Response.json({...sample, files: [{...sample.files[0], deferred: false, diff_html: "<pre>nested patch</pre>"}]}))
            .mockResolvedValueOnce(Response.json({...sample, repo: "/outer/other", range: null, subject: "Other repository", files: []}))
        vi.stubGlobal("fetch", fetcher)
        const router = createRouter({history: createMemoryHistory(), routes: [{path: "/containers/:name/commits/:rev", component: CommitView}]})
        await router.push({path: "/containers/c/commits/main", query: {directory: "/outer/nested/docs"}})
        const wrapper = mount(CommitView, {global: {plugins: [router], stubs: {TitleBar: true, FileDrawer: true}}})
        await flushPromises()
        const request = (index: number) => new URL(String(fetcher.mock.calls[index]![0]), "http://localhost").searchParams
        expect(request(0).get("directory")).toBe("/outer/nested/docs")
        expect(wrapper.findAll("a").find(a => a.text().includes("Nested change"))!.attributes("href"))
            .toContain("?directory=%2Fouter%2Fnested")
        expect(wrapper.findAll("a").find(a => a.text().includes("large.txt"))!.attributes("href"))
            .toContain("file=%2Fouter%2Fnested%2Flarge.txt")
        await wrapper.get('button[aria-expanded="false"]').trigger("click")
        await flushPromises()
        expect(request(1).get("directory")).toBe("/outer/nested")
        expect(request(1).get("rev")).toBe("base..main")
        expect(wrapper.text()).toContain("nested patch")
        await router.push({path: "/containers/c/commits/main", query: {directory: "/outer/other/docs"}})
        await flushPromises()
        expect(fetcher).toHaveBeenCalledTimes(3)
        expect(request(2).get("directory")).toBe("/outer/other/docs")
        expect(wrapper.text()).toContain("Other repository")
        expect(wrapper.text()).not.toContain("nested patch")
    })

    it("lists deleted files without current-checkout links", async () => {
        const wrapper = await render(Response.json({sha: "abcdef", subject: "Delete", message: "Delete", author: "Tester", time: "today", repo: "/repo", files: [
            {path: "gone.py", status: "D", added: 0, removed: 1, binary: false, diff_html: "<pre>-old</pre>"},
        ]}))
        expect(wrapper.get(".file-list").text()).toContain("gone.py")
        expect(wrapper.get(".file-diff h2").text()).toBe("gone.py")
        expect(wrapper.findAll(".commit-review a")).toHaveLength(0)
        expect(wrapper.get(".diff").text()).toContain("-old")
    })

    it("explains commit size and range limits on 413", async () => {
        const wrapper = await render(new Response('{"error":"too_large"}', {status: 413}))
        expect(wrapper.get('[role="alert"]').text()).toContain("100 commits")
        expect(wrapper.get('[role="alert"]').text()).toContain("smaller range")
    })

    it("reports an unknown commit", async () => {
        const wrapper = await render(new Response("", {status: 404}))
        expect(wrapper.get('[role="alert"]').text()).toContain("Commit not found")
    })
})
