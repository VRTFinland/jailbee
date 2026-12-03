// This entry runs only in the opaque-origin renderer frame, never in the app.
import mermaid from 'mermaid'

let accepted = false
window.addEventListener('message', async event => {
    if (accepted || event.source !== parent || event.data?.type !== 'mermaid-render') return
    const {source, colors} = event.data
    if (typeof source !== 'string' || !Array.isArray(colors) || colors.length !== 5 || !colors.every(c => typeof c === 'string')) return
    accepted = true
    try {
        mermaid.initialize({
            startOnLoad: false, securityLevel: 'strict', suppressErrorRendering: true,
            // Source directives must not override isolation, font or theme settings.
            secure: ['secure', 'securityLevel', 'startOnLoad', 'suppressErrorRendering', 'maxTextSize', 'maxEdges', 'theme', 'themeVariables', 'themeCSS', 'fontFamily', 'htmlLabels', 'flowchart', 'dompurifyConfig', 'look', 'layout'],
            htmlLabels: false, flowchart: {htmlLabels: false},
            fontFamily: colors[4] || 'sans-serif',
            theme: 'base', themeVariables: {
                background: colors[0], primaryColor: colors[2], primaryTextColor: colors[1],
                primaryBorderColor: colors[3], lineColor: colors[1], textColor: colors[1],
                secondaryColor: colors[0], tertiaryColor: colors[0], fontFamily: colors[4] || 'sans-serif',
                dropShadow: 'none',
            },
        })
        const {svg} = await mermaid.render('jailbee-diagram', source)
        parent.postMessage({type: 'mermaid-result', svg}, '*')
    } catch {
        parent.postMessage({type: 'mermaid-result'}, '*')
    }
})
parent.postMessage({type: 'mermaid-ready'}, '*')
