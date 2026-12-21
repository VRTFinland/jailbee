import type {RouteLocationNormalized} from 'vue-router'

export function routeViewKey(route?: Pick<RouteLocationNormalized, 'name' | 'params' | 'path'>): string {
    return route?.name === 'container-files' ? `container-files:${route.params.name}` : route?.path ?? ''
}
