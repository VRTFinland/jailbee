// Mermaid inserts styles while measuring its SVG. It must never run in the app
// document: the opaque-origin sandbox has its own policy and no app credentials.
export function renderDiagram(source: string, colors: string[], signal: AbortSignal): Promise<string> {
    return new Promise((resolve, reject) => {
        if (signal.aborted) { reject(new Error('Diagram rendering cancelled')); return }
        const frame = document.createElement('iframe')
        frame.className = 'mermaid-renderer'
        frame.tabIndex = -1
        frame.setAttribute('sandbox', 'allow-scripts')
        frame.setAttribute('aria-hidden', 'true')
        frame.src = new URL('mermaid-renderer.html', document.baseURI).href
        const timeout = setTimeout(() => finish(new Error('Diagram rendering timed out')), 30_000)
        function finish(error?: Error, svg?: string) {
            clearTimeout(timeout)
            window.removeEventListener('message', receive)
            signal.removeEventListener('abort', abort)
            frame.remove()
            if (error) reject(error)
            else resolve(svg!)
        }
        function abort() { finish(new Error('Diagram rendering cancelled')) }
        function receive(event: MessageEvent) {
            if (event.source !== frame.contentWindow || event.origin !== 'null') return
            if (event.data?.type === 'mermaid-ready') {
                frame.contentWindow?.postMessage({type: 'mermaid-render', source, colors}, '*')
            } else if (event.data?.type === 'mermaid-result') {
                if (typeof event.data.svg === 'string') finish(undefined, event.data.svg)
                else finish(new Error('Invalid diagram'))
            }
        }
        frame.addEventListener('error', () => finish(new Error('Diagram renderer unavailable')), {once: true})
        signal.addEventListener('abort', abort, {once: true})
        window.addEventListener('message', receive)
        document.body.append(frame)
    })
}
