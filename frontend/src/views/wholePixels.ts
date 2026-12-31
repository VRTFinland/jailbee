import {onBeforeUnmount, onMounted, type Ref} from "vue"

/**
 * Give every Gallery group a height in whole pixels, whatever its samples
 * measure: a fraction would move each later group off the pixel grid and
 * change how its borders are drawn. The samples keep their own size.
 */
export function useWholePixelGroups(root: Ref<HTMLElement | undefined>) {
    let observer: ResizeObserver | undefined
    onMounted(() => {
        if (typeof ResizeObserver === "undefined") return
        observer = new ResizeObserver(entries => {
            for (const group of new Set(entries.map(entry => entry.target.parentElement))) {
                if (!group) continue
                group.style.minHeight = ""
                group.style.minHeight = `${Math.ceil(group.getBoundingClientRect().height)}px`
            }
        })
        for (const child of root.value?.querySelectorAll(".group > *") ?? []) observer.observe(child)
    })
    onBeforeUnmount(() => observer?.disconnect())
}
