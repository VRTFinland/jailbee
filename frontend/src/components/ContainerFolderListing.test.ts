import {mount} from "@vue/test-utils"
import {describe, expect, it} from "vitest"
import ContainerFolderListing from "./ContainerFolderListing.vue"

describe("container folder listing", () => {
    it("navigates rows and toggles hidden files without a duplicate path row", async () => {
        const wrapper = mount(ContainerFolderListing, {props: {
            container: "alpha-c", path: "/home/dev", total: 2, truncated: true,
            entries: [{name: "docs", type: "directory", size: 0, mtime: 0, symlink_target: null}],
        }})
        expect(wrapper.text()).toContain("Showing 1 of 2")
        await wrapper.get('button[aria-label="Show hidden files"]').trigger("click")
        expect(wrapper.emitted("hidden-change")?.[0]).toEqual([true])
        const docs = wrapper.get('a[aria-label="Open docs"]')
        expect(docs.attributes("href")).toBe("/#/containers/alpha-c/files/home/dev/docs")
        await docs.trigger("click", {ctrlKey: true})
        expect(wrapper.emitted("navigate")).toBeUndefined()
        await docs.trigger("click")
        expect(wrapper.emitted("navigate")?.[0]).toEqual(["/home/dev/docs"])
        expect(wrapper.find('nav[aria-label="Folder path"]').exists()).toBe(false)
        expect(wrapper.find('a[aria-label="Open /home"]').exists()).toBe(false)
    })

    it("keeps escaped hostile names inert beside ordinary entries", async () => {
        const wrapper = mount(ContainerFolderListing, {props: {
            container: "alpha-c", path: "/repo", total: 2, truncated: false,
            entries: [
                {name: "bad\\\\xff", type: "file", size: 1, mtime: 0, symlink_target: null, navigable: false},
                {name: "good", type: "file", size: 1, mtime: 0, symlink_target: null, navigable: true},
            ],
        }})
        expect(wrapper.text()).toContain("cannot open")
        expect(wrapper.findAll('a').map(link => link.attributes('aria-label'))).toEqual(['Open good'])
        await wrapper.get('a[aria-label="Open good"]').trigger("click")
        expect(wrapper.emitted("navigate")?.[0]).toEqual(["/repo/good"])
    })
})
