import {describe, expect, it} from 'vitest'
import {sessionCache} from './sessionCache'
import type {FrontPageView} from '../../protocol'

const view = (sessions: object[][]) => ({repos: [{containers: sessions.map((list, i) => ({name: `c${i}`, card: {sessions: list}}))}]}) as unknown as FrontPageView

describe('sessionCache', () => {
    it("reads the open session's cache state and age from the front page view, whichever container holds it", () => {
        const v = view([[{session_id: 'a', cache_state: 'warm', cache_age_seconds: 5}], [{session_id: 'b', cache_state: 'cooling', cache_age_seconds: 250}]])
        expect(sessionCache(v, 'b')).toEqual({state: 'cooling', age: 250})
        expect(sessionCache(v, 'a')).toEqual({state: 'warm', age: 5})
    })
    it('has no reading for an unknown session, a session without one (busy) or no view', () => {
        expect(sessionCache(view([[{session_id: 'a', cache_state: null}]]), 'a')).toBeNull()
        expect(sessionCache(view([[{session_id: 'a'}]]), 'zzz')).toBeNull()
        expect(sessionCache(null, 'a')).toBeNull()
    })
})
