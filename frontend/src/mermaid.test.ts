import {afterEach, describe, expect, it, vi} from 'vitest'
import {startMermaid} from './mermaid'

const renderer = vi.hoisted(() => ({renderDiagram: vi.fn(), loaded: vi.fn()}))
vi.mock('./mermaidRenderer', () => { renderer.loaded(); return {renderDiagram: renderer.renderDiagram} })

async function settle() { for (let i = 0; i < 10; i++) await new Promise(resolve => setTimeout(resolve, 0)) }
function fixture(source = 'graph LR\nA-->B') {
    const root = document.createElement('div')
    const block = document.createElement('pre')
    block.dataset.mermaid = ''
    const code = document.createElement('code')
    code.textContent = source
    block.append(code); root.append(block); document.body.append(root)
    return {root, block, code}
}
let stop = () => {}
afterEach(() => { stop(); document.body.replaceChildren(); vi.clearAllMocks(); vi.unstubAllGlobals() })

describe('Markdown diagrams', () => {
    it('does not load the renderer for ordinary Markdown', async () => {
        const root = document.createElement('div')
        root.innerHTML = '<pre><code>ordinary code</code></pre>'
        document.body.append(root)
        stop = startMermaid(root)
        await settle()
        expect(renderer.loaded).not.toHaveBeenCalled()
        expect(renderer.renderDiagram).not.toHaveBeenCalled()
    })

    it('retains the source when parsing or decoding fails and releases image URLs', async () => {
        renderer.renderDiagram.mockRejectedValueOnce(new Error('invalid source'))
        const revoke = vi.fn()
        vi.stubGlobal('URL', {createObjectURL: vi.fn(() => 'blob:diagram'), revokeObjectURL: revoke})
        const {root, block, code} = fixture('not a diagram')
        stop = startMermaid(root)
        await settle()
        expect(code.hidden).toBe(false)
        expect(code.textContent).toBe('not a diagram')
        expect(root.querySelector('img')).toBeNull()
        renderer.renderDiagram.mockResolvedValue('<svg/>')
        code.textContent = 'graph LR\nA-->B'
        await settle()
        const image = block.querySelector('img')!
        image.dispatchEvent(new Event('error'))
        expect(block.querySelector('img')).toBeNull()
        expect(code.hidden).toBe(false)
        expect(revoke).toHaveBeenCalledExactlyOnceWith('blob:diagram')
    })

    it('uses scoped tokens for light, dark and e-ink and revokes replaced and removed images', async () => {
        renderer.renderDiagram.mockResolvedValue('<svg/>')
        const revoke = vi.fn()
        let count = 0
        vi.stubGlobal('URL', {createObjectURL: vi.fn(() => `blob:${++count}`), revokeObjectURL: revoke})
        const {root, block} = fixture()
        root.dataset.theme = 'light'
        // jsdom does not resolve inherited custom properties, so put test values on the block.
        block.style.cssText = '--md-surface: white; --md-on-surface: black; --md-primary-container: ivory; --md-outline: gray; --md-font-body: serif'
        stop = startMermaid(root)
        await settle()
        expect(renderer.renderDiagram).toHaveBeenLastCalledWith(expect.any(String), ['white', 'black', 'ivory', 'gray', 'serif'], expect.any(AbortSignal))
        block.style.setProperty('--md-surface', 'black')
        root.dataset.theme = 'dark'
        await settle()
        expect(renderer.renderDiagram).toHaveBeenLastCalledWith(expect.any(String), ['black', 'black', 'ivory', 'gray', 'serif'], expect.any(AbortSignal))
        expect(revoke).toHaveBeenCalledWith('blob:1')
        block.style.setProperty('--md-outline', 'black')
        root.dataset.profile = 'eink'
        await settle()
        expect(renderer.renderDiagram).toHaveBeenLastCalledWith(expect.any(String), ['black', 'black', 'ivory', 'black', 'serif'], expect.any(AbortSignal))
        block.remove()
        await settle()
        expect(revoke).toHaveBeenCalledWith('blob:3')
        expect(renderer.renderDiagram).toHaveBeenCalledTimes(3)
    })

    it('ignores a stale render after source replacement or shutdown', async () => {
        let complete!: (svg: string) => void
        renderer.renderDiagram.mockImplementationOnce(() => new Promise<string>(resolve => { complete = resolve }))
        const create = vi.fn(() => 'blob:diagram')
        vi.stubGlobal('URL', {createObjectURL: create, revokeObjectURL: vi.fn()})
        const {root} = fixture()
        stop = startMermaid(root)
        await settle()
        stop()
        complete('<svg/>')
        await settle()
        expect(create).not.toHaveBeenCalled()
        expect(root.querySelector('img')).toBeNull()
    })

    it('renders only inert images and keeps source until the image loads', async () => {
        renderer.renderDiagram.mockResolvedValue('<svg><script>bad()</script></svg>')
        const create = vi.fn((_blob: Blob) => 'blob:diagram')
        vi.stubGlobal('URL', {createObjectURL: create, revokeObjectURL: vi.fn()})
        const {root, code} = fixture()
        stop = startMermaid(root)
        await settle()
        expect(renderer.renderDiagram).toHaveBeenCalledWith('graph LR\nA-->B', expect.any(Array), expect.any(AbortSignal))
        expect(root.querySelector('svg, script, iframe')).toBeNull()
        const image = root.querySelector('img')!
        expect(image.src).toBe('blob:diagram')
        expect(create.mock.calls[0]![0]).toBeInstanceOf(Blob)
        expect(code.hidden).toBe(false)
        image.dispatchEvent(new Event('load'))
        expect(code.hidden).toBe(true)
    })
})
