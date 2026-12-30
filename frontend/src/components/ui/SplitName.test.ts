import {mount} from "@vue/test-utils"
import {expect, it} from "vitest"
import SplitName from "./SplitName.vue"

it("keeps a short name whole and the end of a long one apart", () => {
    expect(mount(SplitName, {props: {name: "short-name"}}).findAll(".split-name > span").map(part => part.text())).toEqual(["short-name"])
    expect(mount(SplitName, {props: {name: "authentication-sessions"}}).findAll(".split-name > span").map(part => part.text()))
        .toEqual(["authentication-s", "essions"])
})
