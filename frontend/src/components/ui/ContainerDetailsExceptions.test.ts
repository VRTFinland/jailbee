// The details panel's exceptions, from the server's recorded `exceptions` sample.
import {mount} from "@vue/test-utils"
import {describe, expect, it} from "vitest"
import {createMemoryHistory, createRouter} from "vue-router"
import type {ContainerRow} from "../../protocol"
import samples from "../../test-data/protocol-samples.json"

const sample = (name: string) =>
    (samples.front_pages.exceptions as {repos: {containers: ContainerRow[]}[]}).repos[0]!.containers.find(c => c.name === name)!
const stubRouter = () => createRouter({history: createMemoryHistory(), routes: [{path: "/containers/:name", name: "container", component: {template: "<div />"}}]})

describe("Container details exceptions section", () => {
    async function details(name: string, fields: string[] | null = []) {
        const {default: ContainerDetails} = await import("./ContainerDetails.vue")
        const value = sample(name)
        return mount(ContainerDetails, {props: {details: {name, card: value.card!, history: [], uptime_seconds: null, base_image: null, mode: "clone"}, fields}, global: {plugins: [stubRouter()]}})
    }
    it("lists every exception in full, whatever the field selection", async () => {
        const mounts = await details("work-mounts")
        const section = mounts.get('[data-section="exceptions"]')
        expect(section.get('[data-section="mounts"]').attributes("id")).toBe("container-work-mounts-mounts")
        expect(section.findAll('[data-section="mounts"] li').map(li => li.text())).toEqual([
            "D docs — attached, access mode unknown, 42 min left", "S ssh — off", "N npm — attached, access mode unknown, 5 min left",
            "K kube — attached, access mode unknown, 2h left", "G gh — attached, access mode unknown, 5h left",
            "L legacy — attached, access mode unknown, no expiry, not in the repository configuration"])
        expect(section.text()).toContain("Extra egress: none")
        const loose = await details("work-loose")
        expect(loose.find('[data-section="exceptions"]').text()).not.toContain("Network:")
        expect(loose.get('[data-section="exceptions"]').text()).toContain("Mounts: none")
        const egress = await details("work-egress")
        expect(egress.findAll('[data-section="exceptions"] [data-egress] li').map(li => li.text())).toEqual(["pypi.org", "registry.npmjs.org"])
    })
})
