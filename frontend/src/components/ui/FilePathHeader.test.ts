import {mount} from "@vue/test-utils"
import {getByRole} from "@testing-library/dom"
import {afterEach, describe, expect, it} from "vitest"
import {nextTick} from "vue"
import FilePathHeader from "./FilePathHeader.vue"

afterEach(() => { document.body.innerHTML = "" })

describe("FilePathHeader", () => {
    it('shows root once without a parent or ancestor menu', () => {
        const header = mount(FilePathHeader, {props: {path: '/'}})
        expect(header.text()).toBe('/')
        expect(header.get('.file-current').attributes('title')).toBe('/')
        expect(header.find('.file-parent').exists()).toBe(false)
        expect(header.find('button').exists()).toBe(false)
        header.unmount()
    })

    it('shows a root-level file without a parent and navigates to root', async () => {
        const header = mount(FilePathHeader, {attachTo: document.body, props: {path: '/notes.md'}})
        expect(header.get('.file-current').text()).toBe('notes.md')
        expect(header.find('.file-parent').exists()).toBe(false)
        expect(header.findAll('[aria-hidden="true"]').map(item => item.text())).toEqual(['/'])
        getByRole(header.element, 'button', {name: 'Ancestor directories'}).click()
        await nextTick()
        expect([...document.querySelectorAll('[role="menuitem"]')].map(item => item.textContent?.trim())).toEqual(['/'])
        getByRole(document.body, 'menuitem', {name: '/'}).click()
        await nextTick()
        expect(header.emitted('navigate')).toEqual([['/']])
        header.unmount()
    })

    it("lists the parent in the menu when no direct link is supplied", async () => {
        const header = mount(FilePathHeader, {attachTo: document.body, props: {path: '/repo/docs/one.md'}})
        getByRole(header.element, 'button', {name: 'Ancestor directories'}).click()
        await nextTick()
        getByRole(document.body, 'menuitem', {name: /^\/repo\/docs$/}).click()
        expect(header.emitted('navigate')).toEqual([['/repo/docs']])
        header.unmount()
    })

    it("shows the current title and navigates to an ancestor", async () => {
        const header = mount(FilePathHeader, {attachTo: document.body, props: {path: "/repo/docs/one.md", href: (path: string) => `/#/files?file=${encodeURIComponent(path)}`}})
        expect(header.get('[title="one.md"]').text()).toBe("one.md")
        const parent = getByRole(header.element, "link", {name: "docs"})
        expect(parent.getAttribute("href")).toBe("/#/files?file=%2Frepo%2Fdocs")
        expect(parent.getAttribute("title")).toBe("/repo/docs")
        const modified = new MouseEvent("click", {bubbles: true, cancelable: true, ctrlKey: true})
        parent.addEventListener("click", event => event.preventDefault(), {once: true})
        parent.dispatchEvent(modified)
        expect(header.emitted("navigate")).toBeUndefined()
        parent.click()
        await nextTick()
        expect(header.emitted("navigate")).toEqual([["/repo/docs"]])
        expect(header.get('[title="one.md"]').element.tagName).toBe("SPAN")
        const trigger = getByRole(header.element, "button", {name: "Ancestor directories"})
        expect(trigger.getAttribute("title")).toBe("Ancestor directories")
        trigger.click()
        await nextTick()
        expect([...document.querySelectorAll('[role="menuitem"]')].map(item => item.textContent?.trim())).toEqual(['/','/repo'])
        getByRole(document.body, "menuitem", {name: /^\/repo$/}).click()
        await nextTick()
        expect(header.emitted("navigate")).toEqual([["/repo/docs"], ["/repo"]])
        header.unmount()
    })
})
