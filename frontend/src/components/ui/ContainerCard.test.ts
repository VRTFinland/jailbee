import {mount} from "@vue/test-utils"
import {describe, expect, it} from "vitest"
import {createMemoryHistory} from "vue-router"
import {createAppRouter} from "../../router"
import type {ContainerRow} from "../../protocol"
import ContainerCard from "./ContainerCard.vue"

const row: ContainerRow = {
    name: "alpha", indent: "", agent: "waiting", state: "Running", phase: null,
    cells: ["alpha"], depth: 0, orchestrator: false, child_count: 0, child: null,
    card: {sessions: [{agent: "one", state: "waiting", activity_age_seconds: 300},
        {agent: "two", state: "busy", activity_age_seconds: 10}],
    cpu: {percent: null, limit_cores: null, load_level: "ok"},
    memory: {used_bytes: null, limit_bytes: null, load_level: "ok"}, git: {ahead: null, behind: null}},
}
function render(value: ContainerRow) {
    return mount(ContainerCard, {props: {row: value}, global: {plugins: [createAppRouter(createMemoryHistory())]}})
}

describe("ContainerCard", () => {
    it.each([["waiting", "waiting for you"], ["busy", "working"], ["idle", "idle"], ["shell", "shell"], ["error:quota", "API error: quota"], ["mystery", "mystery"]])("words and illustrates %s", (agent, label) => {
        const card = render({...row, agent})
        expect(card.get(".state-word").text()).toBe(label)
        expect(card.find(".ring svg").exists()).toBe(true)
    })
    it.each(["Running", "Frozen", "Stopped"])("words container state %s without an agent", state => {
        expect(render({...row, agent: null, state}).get(".state-word").text()).toBe(state.toLowerCase())
    })
    it("labels sessions and uses the selected state's age, not a newer unrelated session", () => {
        const card = render(row)
        expect(card.get('[aria-label="Latest activity 5m ago"]').text()).toContain("5m")
        expect(card.get(".state-word").text()).toBe("waiting for you")
        expect(card.find('[data-status="waiting"]').exists()).toBe(false)
        expect(card.findAll("[data-session]").map(x => x.attributes("aria-label"))).toEqual(["one: waiting for you", "two: working"])
    })
    it("describes the container link with its state and activity", () => {
        const card = render(row)
        const description = card.get('a').attributes('aria-describedby')
        expect(description).toBeTruthy()
        expect(card.get(`[id="${description}"]`).text()).toBe('waiting for you · 5m')
    })
    it("provides words for load states independently of their colour", () => {
        const card = render({...row, card: {...row.card!, cpu: {...row.card!.cpu, percent: 380, load_level: "hi"}, memory: {...row.card!.memory, used_bytes: 1024, load_level: "mid"}}})
        expect(card.get('[aria-label="CPU 380%: high load"]').text()).toContain('high load')
        expect(card.get('[aria-label="Memory 1 KiB: moderate load"]').text()).toContain('moderate load')
    })
    it("shows labelled optional facts and hides absent ones", () => {
        const empty = render(row)
        expect(empty.find('[aria-label^="Pull request"]').exists()).toBe(false)
        expect(empty.find('[aria-label$="unread inbox messages"]').exists()).toBe(false)
        const full = render({...row, card: {...row.card!, pr: {number: 42, state: "draft"}, inbox_unread: 3, warnings: [{kind: "conflict", label: "Conflict"}], network: "loose"}})
        expect(full.get('[aria-label="Pull request 42: draft"]').text()).toContain("42")
        expect(full.find('[aria-label="3 unread inbox messages"]').exists()).toBe(true)
        expect(full.find('[aria-label="Conflict"]').exists()).toBe(true)
        expect(full.find('[aria-label="Network: loose"]').exists()).toBe(true)
    })
    it("reports unavailable metrics and git counts without inventing zeroes", () => {
        const card = render(row)
        expect(card.get('[aria-label="CPU unknown: load unavailable"]').text()).toContain("?")
        expect(card.get('[aria-label="Memory ?: load unavailable"]').text()).toContain("?")
        expect(card.get('[aria-label="Git: ahead unavailable, behind unavailable"]').text()).toContain("↑? ↓?")
    })
})
