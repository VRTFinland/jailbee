// Fresh tokens per second; unknown and discontinuous intervals remain gaps.
export function tokenRates(samples: {at: string; fresh_tokens?: number | null}[]) {
    return samples.map((sample, i) => {
        const previous = samples[i - 1]
        const elapsed = previous ? (Date.parse(sample.at) - Date.parse(previous.at)) / 1000 : NaN
        const delta = sample.fresh_tokens != null && previous?.fresh_tokens != null ? sample.fresh_tokens - previous.fresh_tokens : NaN
        return {at: sample.at, value: elapsed > 0 && elapsed <= 60 && delta >= 0 ? delta / elapsed : null}
    })
}
