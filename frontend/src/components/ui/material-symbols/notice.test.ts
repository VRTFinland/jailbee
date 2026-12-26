import {describe, expect, it} from "vitest"
import notice from "./NOTICE.md?raw"
import {ICON_NAMES} from "./paths"

/** [dashboard name, source] rows of the NOTICE table, which lists every bundled icon. */
function noticeRows(markdown: string): string[][] {
    const lines = markdown.split("\n")
    const header = lines.findIndex((line) => line.startsWith("| Dashboard name |"))
    if (header < 0) return []
    const rows: string[][] = []
    // Skip the header and its delimiter row.
    for (const line of lines.slice(header + 2)) {
        if (!line.startsWith("|")) break
        rows.push(line.split("|").slice(1, 3).map((cell) => cell.trim()))
    }
    return rows
}

describe("icon catalogue", () => {
    const rows = noticeRows(notice)
    const listed = rows.map(([name]) => name)

    it("reads a non-empty catalogue on both sides", () => {
        expect(ICON_NAMES.length).toBeGreaterThan(0)
        expect(listed.length).toBeGreaterThan(0)
    })

    it("lists every bundled icon in NOTICE.md", () => {
        expect(ICON_NAMES.filter((name) => !listed.includes(name))).toEqual([])
    })

    it("lists no icon that is not bundled", () => {
        expect(listed.filter((name) => !(ICON_NAMES as string[]).includes(name))).toEqual([])
    })

    it("records a source for every icon", () => {
        expect(rows.filter(([, source]) => !source).map(([name]) => name)).toEqual([])
    })

    it("maps globe to the public symbol", () => {
        expect(rows.find(([name]) => name === "globe")?.[1]).toBe("public")
    })

    it("attributes no in-house glyph to Material Symbols", () => {
        const inHouse = rows.filter(([, source]) => source === "none (in-house)").map(([name]) => name)
        expect(inHouse.sort()).toEqual(["campaign", "theme-toggle"])
    })

    it("lists each icon once", () => {
        expect(listed.filter((name, index) => listed.indexOf(name) !== index)).toEqual([])
    })
})
