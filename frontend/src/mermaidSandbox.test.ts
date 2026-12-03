import {afterEach, expect, it, vi} from 'vitest'

const mermaid = vi.hoisted(() => ({initialize: vi.fn(), render: vi.fn()}))
vi.mock('mermaid', () => ({default: mermaid}))
afterEach(() => { vi.clearAllMocks(); vi.resetModules() })

it('pins strict rendering and token themes against source directives, and replies with SVG only', async () => {
    const post = vi.spyOn(parent, 'postMessage').mockImplementation(() => {})
    mermaid.render.mockResolvedValue({svg: '<svg/>', bindFunctions: vi.fn()})
    await import('./mermaidSandbox')
    expect(post).toHaveBeenCalledWith({type: 'mermaid-ready'}, '*')
    const colors = ['white', 'black', 'ivory', 'gray', 'serif']
    window.dispatchEvent(new MessageEvent('message', {source: null, data: {type: 'mermaid-render', source: 'forged', colors}}))
    window.dispatchEvent(new MessageEvent('message', {source: window, data: {type: 'mermaid-render', source: 'invalid', colors: []}}))
    expect(mermaid.initialize).not.toHaveBeenCalled()
    window.dispatchEvent(new MessageEvent('message', {source: window, data: {type: 'mermaid-render', source: 'graph LR; A-->B', colors}}))
    await vi.waitFor(() => expect(post).toHaveBeenCalledWith({type: 'mermaid-result', svg: '<svg/>'}, '*'))
    expect(mermaid.initialize).toHaveBeenCalledWith(expect.objectContaining({
        securityLevel: 'strict', htmlLabels: false, flowchart: {htmlLabels: false},
        secure: ['secure', 'securityLevel', 'startOnLoad', 'suppressErrorRendering', 'maxTextSize', 'maxEdges', 'theme', 'themeVariables', 'themeCSS', 'fontFamily', 'htmlLabels', 'flowchart', 'dompurifyConfig', 'look', 'layout'],
        themeVariables: expect.objectContaining({background: 'white', primaryTextColor: 'black', primaryColor: 'ivory', primaryBorderColor: 'gray', fontFamily: 'serif', dropShadow: 'none'}),
    }))
    expect(mermaid.render).toHaveBeenCalledWith('jailbee-diagram', 'graph LR; A-->B')
})
