import {flushPromises, mount} from "@vue/test-utils"
import {afterEach, describe, expect, it, vi} from "vitest"
import {createMemoryHistory, createRouter} from "vue-router"
import CommitView from "./CommitView.vue"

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
        expect(link.attributes("href")).toBe("/#/containers/c/commits/abcdef123456")
        expect(link.text()).toContain("abcdef1")
        expect(wrapper.text()).toContain("Alice")
        expect(wrapper.text().indexOf("First change")).toBeLessThan(wrapper.text().indexOf("combined"))
    })

    it("reports an unknown commit", async () => {
        const wrapper = await render(new Response("", {status: 404}))
        expect(wrapper.get('[role="alert"]').text()).toContain("Commit not found")
    })
})
