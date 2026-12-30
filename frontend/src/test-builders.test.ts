// The builders must produce what the server sends: each case rebuilds a
// message `tests/web_samples.py` recorded from the real server.
import {describe, expect, it} from "vitest"
import samples from "./test-data/protocol-samples.json"
import {
    actionEntry,
    assistantEntry,
    container,
    repoGroup,
    snapshotOf,
    START,
    subagentEntry,
    thinkingEntry,
    toolCallEntry,
    toolResultEntry,
    transcriptView,
    userEntry,
} from "./test-builders"

const pages = samples.front_pages

describe("protocol builders match the recorded server output", () => {
    it("front page: no repositories", () => {
        expect(snapshotOf().view).toEqual(pages.none)
    })

    it("front page: a repository without containers", () => {
        expect(snapshotOf([repoGroup("work")]).view).toEqual(pages.empty_repo)
    })

    it("front page: a stopped and a running container", () => {
        const view = snapshotOf([repoGroup("work", container("work-next", "work"), container("work-main", "work", {state: "Stopped"}))]).view
        expect(view).toEqual(pages.stopped_and_running)
    })

    it("front page: git counts against the host branch and a pull request", () => {
        const columns = pages.git_counts.columns
        const view = snapshotOf([repoGroup("work",
            container("work-host", "work", {actions_key: '[true,"Running",null,"strict","clone",null,null,null,null,"1"]', cells: pages.git_counts.repos[0]!.containers[0]!.cells, card: {git: {ahead: 1, behind: 123, wt: "clean", predicted_conflict: false}}}),
            container("work-pr", "work", {actions_key: '[true,"Running",null,"strict","clone",null,null,null,null,"?"]', cells: pages.git_counts.repos[0]!.containers[1]!.cells, card: {git: {ahead: 123, behind: 2, wt: "clean", predicted_conflict: false, target: "pr", ref_label: "vs PR #7 head"}}}),
        )], {columns}).view
        expect(view).toEqual(pages.git_counts)
    })

    it("front page message over the socket", () => {
        // The web server seeds its own column preferences before projecting the snapshot.
        const columns = samples.front_page.view.columns
        const row = container("alpha-one", "alpha", {
            new_session: {effective: null, agents: ["claude"], resumable: []},
        })
        const projected = columns.map(column => row.cells[pages.none.columns.findIndex(field => field.name === column.name)])
        const snapshot = snapshotOf([repoGroup("alpha", {...row, cells: projected})], {columns})
        snapshot.view.quota = [{agent: 'claude', account: 'alex@example.com#12345678', display_label: 'alex', group: null, repos: ['alpha'], containers: ['alpha-one'], observed_at: START, windows: [{name: 'five_hour', used_percentage: 42, resets_at: '2026-11-21T13:00:00Z'}]}]
        expect(snapshot).toEqual(samples.front_page)
    })

    it("transcript view with every entry kind", () => {
        const html = (id: string) => samples.transcript.entries.find(entry => entry.id === id)!.html!
        const view = transcriptView([
            userEntry(0, "Fix the login bug"),
            thinkingEntry(1, 0),
            assistantEntry(1, "Plan:\n\n- read\n- fix", {block: 1, html: html("entry-1:1")}),
            toolCallEntry(1, 2, "toolu_1", "Bash", "Bash  pytest"),
            toolResultEntry(2, "toolu_1", "1 passed"),
            toolCallEntry(3, 0, "toolu_2", "Agent", "Agent  Review it", {description: "Review it"}),
            toolResultEntry(4, "toolu_2", "Looks fine."),
            subagentEntry(4, "toolu_2", "a0123456789abcdef", "Review it"),
            assistantEntry(5, "Done."),
        ], {offset: samples.transcript.offset})
        expect(view).toEqual(samples.transcript)
    })

    it("action queue entry", () => {
        expect(samples.action_state.entries).toEqual([actionEntry(7, ["restart", "alpha-one"])])
    })
})
