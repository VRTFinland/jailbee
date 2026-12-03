import {afterEach, describe, expect, it, vi} from 'vitest'
import {startMermaid} from './mermaid'

const render = vi.fn(async () => ({svg: '<svg xmlns="http://www.w3.org/2000/svg"><text>Diagram</text></svg>'}))
const initialize = vi.fn()
vi.mock('mermaid', () => ({default: {render, initialize}}))

async function settle() { for (let i = 0; i < 10; i++) await new Promise(resolve => setTimeout(resolve, 0)) }

afterEach(() => { document.body.replaceChildren(); vi.clearAllMocks(); vi.unstubAllGlobals() })

describe('Markdown diagrams', () => {
    it('rerenders on a scoped theme change and cleans up old images', async () => {
        const revoke = vi.fn()
        vi.stubGlobal('URL', {createObjectURL: vi.fn(() => 'blob:diagram'), revokeObjectURL: revoke})
        const root = document.createElement('div')
        root.innerHTML = '<section data-theme="light" style="--md-surface: white; --md-on-surface: black"><pre data-mermaid><code>graph LR\nA--&gt;B</code></pre></section>'
        document.body.append(root)
        const stop = startMermaid(root)
        await settle()
        expect(initialize).toHaveBeenLastCalledWith(expect.objectContaining({themeVariables: expect.objectContaining({background: 'white'})}))
        const section = root.querySelector('section')!
        section.style.setProperty('--md-surface', 'black')
        section.dataset.theme = 'dark'
        await settle()
        expect(initialize).toHaveBeenLastCalledWith(expect.objectContaining({themeVariables: expect.objectContaining({background: 'black'})}))
        expect(revoke).toHaveBeenCalledWith('blob:diagram')
        stop()
    })

    it('loads diagrams only when present and retains source when rendering fails', async () => {
        vi.stubGlobal('URL', {createObjectURL: vi.fn(() => 'blob:diagram'), revokeObjectURL: vi.fn()})
        const root = document.createElement('div')
        document.body.append(root)
        const stop = startMermaid(root)
        await settle()
        expect(render).not.toHaveBeenCalled()
        root.innerHTML = '<pre data-mermaid><code>graph LR\nA--&gt;B</code></pre>'
        await settle()
        expect(render).toHaveBeenCalledWith(expect.any(String), 'graph LR\nA-->B')
        expect(root.querySelector('img')).not.toBeNull()
        render.mockRejectedValueOnce(new Error('invalid'))
        root.innerHTML = '<pre data-mermaid><code>invalid</code></pre>'
        await settle()
        expect(root.textContent).toContain('invalid')
        expect(root.querySelector('img')).toBeNull()
        stop()
    })
})
