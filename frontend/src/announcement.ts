import type {InjectionKey, ShallowRef} from 'vue'

export const ANNOUNCEMENT: InjectionKey<ShallowRef<{text: string} | null>> = Symbol('announcement')
