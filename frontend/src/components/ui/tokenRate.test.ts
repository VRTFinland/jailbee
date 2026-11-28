import {describe, expect, it} from 'vitest'
import {tokenRates} from './tokenRate'

describe('fresh token rates', () => {
    it('uses server deltas instead of the changing session total', () => {
        const samples = [
            {at: '2026-01-01T00:00:00Z', fresh_tokens: 100, fresh_token_delta: null},
            {at: '2026-01-01T00:00:10Z', fresh_tokens: 5000120, fresh_token_delta: 20},
        ]
        expect(tokenRates(samples).map(s => s.value)).toEqual([null, 2])
    })

    it('uses elapsed seconds and breaks on missing, decreasing or invalid intervals', () => {
        const times = [0, 10, 30, 40, 50, 60, 60, 55, 130]
        const deltas = [null, 100, 0, null, null, null, 100, 100, 100]
        const samples = times.map((seconds, i) => ({at: new Date(Date.UTC(2026, 0, 1, 0, 0, seconds)).toISOString(), fresh_token_delta: deltas[i]}))
        expect(tokenRates(samples).map(s => s.value)).toEqual([null, 10, 0, null, null, null, null, null, null])
    })
})
