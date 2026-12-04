import type {QuestionSet} from "../questions"

/** Locate source question blocks without re-rendering or trusting raw Markdown as HTML. */
export function questionBlocks(prose: Element | Element[], set: QuestionSet, index: number): HTMLElement[] {
    const documents = Array.isArray(prose) ? prose : [prose]
    const number = set.questions[index]?.number
    if (number === undefined) return []
    // Markdown soft breaks can put prose and several questions in one paragraph.
    // Split only at a real line-leading question marker, preserving all inline
    // nodes from the server's sanitised rendering (and leaving code samples alone).
    for (const paragraph of documents.flatMap(document => Array.from(document.querySelectorAll<HTMLElement>(":scope > p")))) {
        const textNodes = Array.from(paragraph.childNodes).filter(node => node.nodeType === Node.TEXT_NODE)
        for (const node of textNodes.reverse()) {
            // Invalid headers are boundaries too; never highlight them with a valid neighbour.
            const preceding = Array.from(paragraph.childNodes).slice(0, Array.from(paragraph.childNodes).indexOf(node)).map(sibling => sibling.textContent).join("")
            const markers = Array.from(node.textContent!.matchAll(/(?:^|\n)([ \t]*❓)/g)).reverse()
            for (const marker of markers) {
                if (marker.index === 0 && !marker[0].startsWith("\n") && preceding && !/\n[ \t]*$/.test(preceding)) continue
                const offset = marker.index + marker[0].length - marker[1]!.length
                if (node === paragraph.firstChild && offset === 0) continue
                const range = document.createRange()
                range.setStart(node, offset)
                range.setEnd(paragraph, paragraph.childNodes.length)
                const question = document.createElement("p")
                question.append(range.extractContents())
                paragraph.after(question)
            }
        }
    }
    const blocks = documents.flatMap(document => Array.from(document.children)) as HTMLElement[]
    const isHeader = (el: HTMLElement, n: string) => el.tagName === "P" &&
        new RegExp(`^❓ Q${n.replaceAll('.', '\\.')} [-–—] `).test(el.textContent?.trimStart() ?? "") &&
        el.firstElementChild?.tagName === "STRONG" && el.firstElementChild.textContent === `Q${n}`
    const headers = blocks.filter(el => isHeader(el, number))
    const target = headers[set.questions[index]?.occurrence ?? 0]
    const start = target ? blocks.indexOf(target) : -1
    if (start < 0) return []
    const next = blocks.findIndex((el, i) => i > start && el.tagName === "P" && /^\s*❓/.test(el.textContent ?? ""))
    const selected = blocks.slice(start, next < 0 ? undefined : next)
    for (const block of selected) {
        const walker = document.createTreeWalker(block, NodeFilter.SHOW_TEXT)
        const nodes: Text[] = []
        while (walker.nextNode()) nodes.push(walker.currentNode as Text)
        for (const node of nodes) {
            if (node.parentElement?.closest('[data-question-option]')) continue
            const text = node.data
            const lines = [...text.matchAll(/(?:^|\n)([a-z])\) ([^\n]*)/g)]
            if (!lines.length) continue
            const fragment = document.createDocumentFragment()
            let offset = 0
            for (const match of lines) {
                const start = match.index! + (match[0].startsWith('\n') ? 1 : 0)
                fragment.append(text.slice(offset, start))
                const option = document.createElement('span')
                option.dataset.questionOption = match[1]!
                option.textContent = text.slice(start, match.index! + match[0].length)
                fragment.append(option)
                offset = match.index! + match[0].length
            }
            fragment.append(text.slice(offset))
            node.replaceWith(fragment)
        }
        // Include inline Markdown siblings up to the end of the option line.
        for (const option of block.querySelectorAll<HTMLElement>('[data-question-option]')) {
            while (option.nextSibling) {
                const next = option.nextSibling
                if (next.nodeType === Node.TEXT_NODE) {
                    const text = next as Text
                    const newline = text.data.indexOf('\n')
                    if (newline === 0) break
                    if (newline > 0) {
                        text.splitText(newline)
                        option.append(text)
                        break
                    }
                }
                if (next instanceof HTMLElement && next.hasAttribute('data-question-option')) break
                option.append(next)
            }
        }
    }
    return selected
}
