import {describe, expect, it} from "vitest"
import type {ContainerRow, FrontPageView, RepoRow} from "./protocol"
import {menuContainers, menuRepositories, menuSiblings} from "./menuOrder"

function row(name: string, ...ages: (number | null)[]): ContainerRow {
    return {
        name, short_name: name, agent: null, state: "Running", phase: null, cells: [], depth: 0,
        orchestrator: false, child_count: 0, child: null,
        card: {sessions: ages.map(age => ({agent: "claude", state: "idle", activity_age_seconds: age})),
            cpu: {percent: null, limit_cores: null, load_level: "ok"}, memory: {used_bytes: null, limit_bytes: null, load_level: "ok"}, git: {ahead: null, behind: null}},
    } as ContainerRow
}

function view(repos: RepoRow[], extra: Partial<FrontPageView> = {}): FrontPageView {
    return {seq: 1, gathered_at: "", stale: false, stale_reason: null, columns: [], repos, ...extra}
}

const prefixes = (repos: RepoRow[]) => repos.map(repo => repo.prefix)
const names = (rows: ContainerRow[]) => rows.map(row => row.name)

describe("menu repositories", () => {
    const repos = ["delta", "alpha", "charlie", "bravo"].map(prefix => ({prefix, containers: []}))
    const ordered = view(repos, {repository_activity_order: ["charlie", "delta", "alpha", "bravo"], recent_repositories: ["bravo", "alpha"]})

    it("lists recently used first, then the rest in agent-activity order", () => {
        expect(prefixes(menuRepositories(ordered, "recent"))).toEqual(["bravo", "alpha", "charlie", "delta"])
    })
    it("lists by agent activity, ignoring recent use", () => {
        expect(prefixes(menuRepositories(ordered, "activity"))).toEqual(["charlie", "delta", "alpha", "bravo"])
    })
    it("lists by name", () => {
        expect(prefixes(menuRepositories(ordered, "name"))).toEqual(["alpha", "bravo", "charlie", "delta"])
    })
    it("falls back to the full list, by name, when the order lists are empty or missing", () => {
        const empty = view(repos, {repository_activity_order: [], recent_repositories: []})
        expect(prefixes(menuRepositories(empty, "activity"))).toEqual(["alpha", "bravo", "charlie", "delta"])
        expect(prefixes(menuRepositories(view(repos), "recent"))).toEqual(["alpha", "bravo", "charlie", "delta"])
    })
    it("keeps repositories the activity order does not name, and drops names it does not know", () => {
        const partial = view(repos, {repository_activity_order: ["delta", "gone"], recent_repositories: ["gone", "charlie"]})
        expect(prefixes(menuRepositories(partial, "recent"))).toEqual(["charlie", "delta", "alpha", "bravo"])
    })
})

describe("menu containers and siblings", () => {
    const repo: RepoRow = {prefix: "alpha", containers: [row("alpha-c", 50), row("alpha-a", null), row("alpha-b", 5), row("alpha-d", null), row("alpha-e", 5)]}
    const used = view([repo], {recent_containers: {alpha: ["alpha-d", "alpha-c"], beta: ["beta-one"]}})

    it("lists recently used first, then by agent activity, then by name", () => {
        expect(names(menuContainers(used, repo, "recent"))).toEqual(["alpha-d", "alpha-c", "alpha-b", "alpha-e", "alpha-a"])
    })
    it("lists by agent activity, then by name", () => {
        expect(names(menuContainers(used, repo, "activity"))).toEqual(["alpha-b", "alpha-e", "alpha-c", "alpha-a", "alpha-d"])
    })
    it("lists by name", () => {
        expect(names(menuContainers(used, repo, "name"))).toEqual(["alpha-a", "alpha-b", "alpha-c", "alpha-d", "alpha-e"])
    })
    it("falls back to agent activity without recorded use", () => {
        expect(names(menuContainers(view([repo]), repo, "recent"))).toEqual(["alpha-b", "alpha-e", "alpha-c", "alpha-a", "alpha-d"])
    })
    it("orders siblings the same way, without the current container", () => {
        expect(names(menuSiblings(used, repo, "alpha-d", "recent"))).toEqual(["alpha-c", "alpha-b", "alpha-e", "alpha-a"])
        expect(names(menuSiblings(used, repo, "alpha-b", "name"))).toEqual(["alpha-a", "alpha-c", "alpha-d", "alpha-e"])
    })
})
