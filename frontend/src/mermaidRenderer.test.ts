import {afterEach, expect, it, vi} from 'vitest'
import {renderDiagram} from './mermaidRenderer'

afterEach(() => { document.body.replaceChildren(); vi.useRealTimers() })
function message(frame: HTMLIFrameElement, data: unknown, origin = 'null', source = frame.contentWindow) {
    window.dispatchEvent(new MessageEvent('message', {data, source, origin}))
}

it('isolates rendering and accepts results only from its own opaque-origin frame', async () => {
    const result = renderDiagram('graph LR; A-->B', ['white', 'black', 'white', 'black', 'serif'], new AbortController().signal)
    const frame = document.querySelector('iframe')!
    const post = vi.spyOn(frame.contentWindow!, 'postMessage')
    expect(frame.getAttribute('sandbox')).toBe('allow-scripts')
    expect(frame.src).toBe(new URL('mermaid-renderer.html', document.baseURI).href)
    expect(frame.getAttribute('aria-hidden')).toBe('true')
    message(frame, {type: 'mermaid-ready'})
    expect(post).toHaveBeenCalledWith({type: 'mermaid-render', source: 'graph LR; A-->B', colors: ['white', 'black', 'white', 'black', 'serif']}, '*')
    message(frame, {type: 'mermaid-result', svg: 'forged'}, 'null', window)
    message(frame, {type: 'mermaid-result', svg: 'forged'}, location.origin)
    expect(document.contains(frame)).toBe(true)
    message(frame, {type: 'mermaid-result', svg: '<svg/>'})
    expect(await result).toBe('<svg/>')
    expect(document.contains(frame)).toBe(false)
})

it('removes in-flight frames immediately on cancellation', async () => {
    const controller = new AbortController()
    const result = renderDiagram('graph LR; A-->B', [], controller.signal)
    expect(document.querySelector('iframe')).not.toBeNull()
    controller.abort()
    await expect(result).rejects.toThrow('cancelled')
    expect(document.querySelector('iframe')).toBeNull()
})

it('cleans up after an invalid diagram or an unresponsive renderer', async () => {
    const invalid = renderDiagram('bad', [], new AbortController().signal)
    message(document.querySelector('iframe')!, {type: 'mermaid-result'})
    await expect(invalid).rejects.toThrow('Invalid diagram')
    expect(document.querySelector('iframe')).toBeNull()
    vi.useFakeTimers()
    const timedOut = renderDiagram('bad', [], new AbortController().signal)
    const assertion = expect(timedOut).rejects.toThrow('timed out')
    await vi.advanceTimersByTimeAsync(30_000)
    await assertion
    expect(document.querySelector('iframe')).toBeNull()
})
