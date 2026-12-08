import {computed, inject, provide, type ComputedRef, type InjectionKey} from 'vue'
import {settings, type ContainerLayout} from '../settings'
import {useMediaQuery} from './usePhoneWidth'

const layoutKey: InjectionKey<ComputedRef<ContainerLayout>> = Symbol('container layout')

function effectiveLayout() {
    const wide = useMediaQuery('(width >= 900px)')
    return computed(() => settings.containerLayout ?? (wide.value && settings.displayProfile !== 'eink' ? 'list' : 'cards'))
}

/** Share one effective layout between routing, rendering and shortcuts. */
export function provideContainerLayout() {
    const layout = effectiveLayout()
    provide(layoutKey, layout)
    return layout
}

export function useContainerLayout() {
    return inject(layoutKey, effectiveLayout, true)
}
