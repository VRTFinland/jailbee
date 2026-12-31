import type {CardSession} from "./cardSessions"

/** Contractions of the routes JailBee ships. Only the display is short: the key stays as configured. */
const LEVELS: Record<string, string> = {high: "h", medium: "m", low: "l"}

/**
 * The model behind a session in a few letters, from its own latest evidence:
 * a recognised native name, or the configured route an alias names. `?` when
 * neither is known; a tier or an agent never stands in for a model.
 */
export function modelLabel({model, route}: Pick<CardSession, "model" | "route">): string {
    if (!model || !route) return "?"
    if (route.source === "native") {
        const family = /^claude-(?:\d+-)*(opus|sonnet|haiku|fable)\b/.exec(model)?.[1]
        return family ? family[0]!.toUpperCase() + family.slice(1) : model
    }
    if (!route.route) return "?"
    return route.builtin ? route.route.replace(/-(high|medium|low)$/, (_, level: string) => `-${LEVELS[level]}`) : route.route
}

/** The evidence in full, one fact per line. A mapping read today never proves what ran. */
export function modelEvidence({model, route}: Pick<CardSession, "model" | "route">): string[] {
    if (!model) return ["Model not reported"]
    const observed = `Last observed model: ${model}`
    if (!route || route.source === "native") return [observed]
    if (!route.route) return [observed, "Route unknown in the current configuration"]
    return [observed, route.source === "route" ? `Route named by that model: ${route.route}`
        : `Current mapping${route.profile ? ` in profile ${route.profile}` : ""}: ${route.route} (it may have changed since)`]
}
