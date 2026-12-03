// Mermaid runs only for server-marked fences. SVG is displayed as an image, not
// inserted into the document, so diagram links and scripts cannot become active.
let serial = Promise.resolve()

export function startMermaid(root: HTMLElement): () => void {
    const states = new Map<HTMLElement, {key: string; controller: AbortController; url?: string}>()
    let stopped = false
    let scheduled = false

    function scan() {
        scheduled = false
        if (stopped) return
        for (const [block, state] of states) {
            if (!root.contains(block)) {
                state.controller.abort()
                if (state.url) URL.revokeObjectURL(state.url)
                states.delete(block)
            }
        }
        for (const block of root.querySelectorAll<HTMLElement>('pre[data-mermaid]')) {
            const code = block.querySelector('code')
            if (!code) continue
            const source = code.textContent ?? ''
            const css = getComputedStyle(block)
            const color = (name: string) => css.getPropertyValue(name).trim()
            const colors = [color('--md-surface'), color('--md-on-surface'), color('--md-primary-container'), color('--md-outline'), color('--md-font-body')]
            const key = JSON.stringify([source, colors])
            const previous = states.get(block)
            if (previous?.key === key) continue
            previous?.controller.abort()
            if (previous?.url) URL.revokeObjectURL(previous.url)
            block.querySelector('img[data-mermaid-image]')?.remove()
            code.hidden = false
            const state = {key, controller: new AbortController(), url: undefined as string | undefined}
            states.set(block, state)
            serial = serial.catch(() => {}).then(async () => {
                try {
                    const {renderDiagram} = await import('./mermaidRenderer')
                    if (stopped || states.get(block) !== state || !root.contains(block)) return
                    const svg = await renderDiagram(source, colors, state.controller.signal)
                    if (stopped || states.get(block) !== state || !root.contains(block)) return
                    const url = URL.createObjectURL(new Blob([svg], {type: 'image/svg+xml'}))
                    state.url = url
                    const image = document.createElement('img')
                    image.dataset.mermaidImage = ''
                    image.alt = 'Mermaid diagram'
                    image.src = url
                    image.addEventListener('load', () => {
                        if (states.get(block) === state) code.hidden = true
                    }, {once: true})
                    image.addEventListener('error', () => {
                        if (states.get(block) !== state) return
                        image.remove(); code.hidden = false
                        URL.revokeObjectURL(url); state.url = undefined
                    }, {once: true})
                    block.append(image)
                } catch {
                    // The escaped source remains readable on any failure.
                }
            })
        }
    }
    function schedule() {
        if (!scheduled) { scheduled = true; queueMicrotask(scan) }
    }
    const observer = new MutationObserver(schedule)
    observer.observe(root, {childList: true, subtree: true, attributes: true, attributeFilter: ['data-theme', 'data-profile']})
    // Theme may be set above the app root, including the document element.
    let ancestor = root.parentElement
    while (ancestor) {
        observer.observe(ancestor, {attributes: true, attributeFilter: ['data-theme', 'data-profile']})
        ancestor = ancestor.parentElement
    }
    scan()
    return () => {
        stopped = true
        observer.disconnect()
        for (const [block, state] of states) {
            state.controller.abort()
            if (state.url) URL.revokeObjectURL(state.url)
            block.querySelector('img[data-mermaid-image]')?.remove()
            const code = block.querySelector('code')
            if (code) code.hidden = false
        }
        states.clear()
    }
}
