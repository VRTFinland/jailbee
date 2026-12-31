import type {HistorySample} from "../../protocol"

export interface ResourceReading {metric: "cpu" | "memory"; history: HistorySample[]; percent?: number | null; usedBytes?: number | null; limitBytes?: number | null; limitCores?: number | null}
const mib = (value: number | null | undefined) => value == null ? null : value / 1048576

/** Processor history in cores instead of the top-style percentage. */
export function coreSeries({history, percent, limitCores}: Omit<ResourceReading, "metric">) {
    return {label: "CPU", unit: "cores", decimals: 2, value: percent == null ? null : percent / 100, limit: limitCores ?? null,
        samples: history.map(s => ({at: s.at, value: s.cpu_percent === null ? null : s.cpu_percent / 100}))}
}

/** One metric's history and current value as `ResourceSparkline` draws them. */
export function resourceSeries({metric, history, percent, usedBytes, limitBytes, limitCores}: ResourceReading) {
    return metric === "cpu"
        ? {label: "CPU", unit: "%", value: percent ?? null, limit: limitCores == null ? null : limitCores * 100,
            samples: history.map(s => ({at: s.at, value: s.cpu_percent}))}
        : {label: "MEM", unit: "MiB", value: mib(usedBytes), limit: mib(limitBytes),
            samples: history.map(s => ({at: s.at, value: mib(s.memory_bytes)}))}
}
