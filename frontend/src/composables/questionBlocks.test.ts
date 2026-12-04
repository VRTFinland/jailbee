import {describe, expect, it} from "vitest"
import {parseQuestionSet} from "../questions"
import {questionBlocks} from "./questionBlocks"

describe("questionBlocks", () => {
    it("splits question option lines into individually addressable elements", () => {
        const prose = document.createElement('div')
        prose.innerHTML = '<p>❓ <strong>Q1</strong> - <strong>Choice</strong>: Pick\na) Alpha\nb) Beta</p>'
        const set = parseQuestionSet('❓ **Q1** - **Choice**: Pick\na) Alpha\nb) Beta')!
        const blocks = questionBlocks(prose, set, 0)
        expect(blocks[0]!.querySelector('[data-question-option="a"]')?.textContent).toBe('a) Alpha')
        expect(blocks[0]!.querySelector('[data-question-option="b"]')?.textContent).toBe('b) Beta')
    })
    it('keeps formatted option content and links within their own option line', () => {
        const prose = document.createElement('div')
        prose.innerHTML = '<p>❓ <strong>Q1</strong> - <strong>Choice</strong>: Pick</p><p>a) Use <strong>bold</strong> and <code>code</code>\nb) Visit <a href="/file">file</a>\nAfter</p>'
        const set = parseQuestionSet('❓ **Q1** - **Choice**: Pick\n\na) Use **bold** and `code`\nb) Visit [file](/file)\nAfter')!
        questionBlocks(prose, set, 0)
        const first = prose.querySelector('[data-question-option="a"]')!
        const second = prose.querySelector('[data-question-option="b"]')!
        expect(first.textContent).toBe('a) Use bold and code')
        expect(first.querySelector('strong')?.textContent).toBe('bold')
        expect(first.querySelector('code')?.textContent).toBe('code')
        expect(second.textContent).toBe('b) Visit file')
        expect(second.querySelector('a')?.getAttribute('href')).toBe('/file')
        expect(prose.textContent).toContain('file\nAfter')
        questionBlocks(prose, set, 0)
        expect(prose.querySelectorAll('[data-question-option]')).toHaveLength(2)
    })
    it.each(["-", "–", "—"])("locates colon-free questions with the %s dash", dash => {
        const set = parseQuestionSet(`❓ **Q6** ${dash} **Build?** Rebuild.\n❓ **Q7** ${dash} **Account**: Ready?`)!
        const prose = document.createElement("div")
        prose.innerHTML = `<p>Context\n❓ <strong>Q6</strong> ${dash} <strong>Build?</strong> Rebuild.\n❓ <strong>Q7</strong> ${dash} <strong>Account</strong>: Ready?</p>`
        expect(questionBlocks(prose, set, 0).map(el => el.textContent)).toEqual([`❓ Q6 ${dash} Build? Rebuild.\n`])
        expect(questionBlocks(prose, set, 1).map(el => el.textContent)).toEqual([`❓ Q7 ${dash} Account: Ready?`])
    })

    it.each([
        "❓ Q2: broken\na) Ignored",
        "❓ <strong>Q2</strong> - <strong>Invalid</strong>: Skip\na) One\na) Duplicate",
        "❓ <strong>Q1</strong> - <strong>Duplicate</strong>: Skip",
    ])("excludes skipped blocks from the neighbouring highlight: %s", malformed => {
        const set = parseQuestionSet("❓ **Q1** - **First**: Keep\n❓ **Q3** - **Last**: End")!
        const prose = document.createElement("div")
        prose.innerHTML = `<p>❓ <strong>Q1</strong> - <strong>First</strong>: Keep\n${malformed}\n❓ <strong>Q3</strong> - <strong>Last</strong>: End</p>`
        expect(questionBlocks(prose, set, 0).map(el => el.textContent)).toEqual(["❓ Q1 - First: Keep\n"])
        expect(questionBlocks(prose, set, 1).map(el => el.textContent)).toEqual(["❓ Q3 - Last: End"])
    })

    it("jumps past a rejected earlier occurrence of the same question number", () => {
        const set = parseQuestionSet("❓ **Q2** - **Pick**: Skip\na) One\na) Duplicate\n❓ **Q2** - **Pick**: Keep\na) Safe")!
        const prose = document.createElement("div")
        prose.innerHTML = '<p>❓ <strong>Q2</strong> - <strong>Pick</strong>: Skip\na) One\na) Duplicate\n❓ <strong>Q2</strong> - <strong>Pick</strong>: Keep\na) Safe</p>'
        expect(questionBlocks(prose, set, 0).map(el => el.textContent)).toEqual(["❓ Q2 - Pick: Keep\na) Safe"])
    })

    it("jumps past a rejected indented header with the same number", () => {
        const set = parseQuestionSet(" ❓ **Q2** - **Bad**: Skip\n❓ **Q2** - **Good**: Keep")!
        const prose = document.createElement("div")
        prose.innerHTML = '<p> ❓ <strong>Q2</strong> - <strong>Bad</strong>: Skip\n❓ <strong>Q2</strong> - <strong>Good</strong>: Keep</p>'
        expect(questionBlocks(prose, set, 0).map(el => el.textContent)).toEqual(["❓ Q2 - Good: Keep"])
    })

    it("locates a line-leading question after bold prose", () => {
        const set = parseQuestionSet("See **this**\n❓ **Q1** - **A**: x")!
        const prose = document.createElement("div")
        prose.innerHTML = '<p>See <strong>this</strong>\n❓ <strong>Q1</strong> - <strong>A</strong>: x</p>'
        expect(questionBlocks(prose, set, 0).map(el => el.textContent)).toEqual(["❓ Q1 - A: x"])
    })

    it("does not turn an inline marker after emphasis into a block boundary", () => {
        const set = parseQuestionSet("❓ **Q1** - **First**: Keep **inline**❓ text\n❓ **Q2** - **Last**: End")!
        const prose = document.createElement("div")
        prose.innerHTML = '<p>❓ <strong>Q1</strong> - <strong>First</strong>: Keep <strong>inline</strong>❓ text\n❓ <strong>Q2</strong> - <strong>Last</strong>: End</p>'
        expect(questionBlocks(prose, set, 0).map(el => el.textContent)).toEqual(["❓ Q1 - First: Keep inline❓ text\n"])
    })

    it("locates full adjacent question blocks without prose mentions or fenced examples", () => {
        const set = parseQuestionSet("Intro mentions Q1.\n❓ **Q12** - **Deploy**: Choose.\na) Canary\n➡️ a: Safe\n❓ **Q1** - **Owner**: Who?")!
        const prose = document.createElement("div")
        prose.innerHTML = '<pre><code>❓ <strong>Q1</strong> - Example</code></pre><p>Intro mentions Q1.\n❓ <strong>Q12</strong> - <strong>Deploy</strong>: Choose.\na) Canary\n➡️ a: Safe\n❓ <strong>Q1</strong> - <strong>Owner</strong>: Who?</p>'
        const first = questionBlocks(prose, set, 0)
        expect(first.map(el => el.textContent)).toEqual(["❓ Q12 - Deploy: Choose.\na) Canary\n➡️ a: Safe\n"])
        expect(questionBlocks(prose, set, 1).map(el => el.textContent)).toEqual(["❓ Q1 - Owner: Who?"])
        expect(prose.querySelector("pre")?.textContent).toBe("❓ Q1 - Example")
        expect(prose.querySelector("p")?.textContent).toBe("Intro mentions Q1.\n")
    })
})
