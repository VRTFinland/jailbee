import {computed, onBeforeUnmount, onMounted, ref} from 'vue'

/** The live second tick used for observation ages; `now` pins gallery samples. */
export function useClock(now: () => number | undefined = () => undefined) {
    const clock = ref(Date.now())
    let timer: ReturnType<typeof setInterval> | undefined
    onMounted(() => {
        if (now() === undefined) timer = setInterval(() => { clock.value = Date.now() }, 1000)
    })
    onBeforeUnmount(() => clearInterval(timer))
    return computed(() => now() ?? clock.value)
}
