// Mermaid runs only for server-marked fences. SVG is displayed as an image, not
// inserted into the document, so diagram links and scripts cannot become active.
let serial = Promise.resolve()
let nextId = 0

export function startMermaid(root: HTMLElement): () => void {
    const states = new Map<HTMLElement, {source: string; key: string; url?: string}>()
    let stopped = false
    let scheduled = false

    function scan() {
        scheduled = false
        if (stopped) return
        for (const [block, state] of states) {
            if (!root.contains(block)) {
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
            const colors = [color('--md-surface'), color('--md-on-surface'), color('--md-primary-container'), color('--md-outline')]
            const key = JSON.stringify([source, colors])
            const previous = states.get(block)
            if (previous?.key === key) continue
            if (previous?.url) URL.revokeObjectURL(previous.url)
            block.querySelector('img[data-mermaid-image]')?.remove()
            code.hidden = false
            const state = {source, key, url: undefined as string | undefined}
            states.set(block, state)
            serial = serial.catch(() => {}).then(async () => {
                try {
                    const {default: mermaid} = await import('mermaid')
                    if (stopped || states.get(block) !== state || !root.contains(block)) return
                    mermaid.initialize({startOnLoad: false, securityLevel: 'strict', suppressErrorRendering: true, theme: 'base', themeVariables: {
                        background: colors[0], primaryColor: colors[2], primaryTextColor: colors[1],
                        primaryBorderColor: colors[3], lineColor: colors[1], textColor: colors[1],
                        secondaryColor: colors[0], tertiaryColor: colors[0],
                    }})
                    const {svg} = await mermaid.render(`jailbee-mermaid-${++nextId}`, source)
                    if (stopped || states.get(block) !== state || !root.contains(block)) return
                    const url = URL.createObjectURL(new Blob([svg], {type: 'image/svg+xml'}))
                    state.url = url
                    const image = document.createElement('img')
                    image.dataset.mermaidImage = ''
                    image.alt = 'Mermaid diagram'
                    image.src = url
                    image.addEventListener('error', () => { image.remove(); code.hidden = false })
                    block.append(image)
                    code.hidden = true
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
        for (const state of states.values()) if (state.url) URL.revokeObjectURL(state.url)
        states.clear()
    }
}
