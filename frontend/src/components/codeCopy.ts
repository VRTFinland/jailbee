import {createApp, h} from "vue"
import CodeCopyButton from "./CodeCopyButton.vue"

export function enhanceCodeBlocks(root: HTMLElement): (() => void)[] {
    return [...root.querySelectorAll<HTMLElement>("pre:not([data-mermaid])")].map(block => {
        const wrapper = document.createElement("div")
        wrapper.className = "code-copy-block"
        block.replaceWith(wrapper)
        wrapper.append(block)
        const target = document.createElement("span")
        wrapper.append(target)
        const app = createApp({render: () => h(CodeCopyButton, {block})})
        app.mount(target)
        return () => { app.unmount(); wrapper.replaceWith(block) }
    })
}
