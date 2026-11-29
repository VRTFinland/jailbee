import {afterEach, describe, expect, it, vi} from 'vitest'
import {needsHomeScreenInstall} from './iosPush'

afterEach(() => vi.unstubAllGlobals())

const iphone = 'Mozilla/5.0 (iPhone; CPU iPhone OS 17_0 like Mac OS X) AppleWebKit/605.1.15 Version/17.0 Mobile/15E148 Safari/604.1'

describe('iOS push availability hint', () => {
    it('requires home screen installation for iOS Safari, including desktop-mode iPad', () => {
        vi.stubGlobal('navigator', {userAgent: iphone, maxTouchPoints: 5})
        vi.stubGlobal('matchMedia', () => ({matches: false}))
        expect(needsHomeScreenInstall()).toBe(true)
        vi.stubGlobal('navigator', {userAgent: 'Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15) AppleWebKit/605.1.15 Version/17.0 Safari/605.1.15', maxTouchPoints: 5})
        expect(needsHomeScreenInstall()).toBe(true)
    })
    it.each([
        {userAgent: iphone, standalone: true},
        {userAgent: iphone, displayMode: true},
        {userAgent: iphone.replace('Version/17.0', 'CriOS/120.0')},
        {userAgent: 'Mozilla/5.0 (Macintosh) Version/17.0 Safari/605.1.15'},
        {userAgent: 'Mozilla/5.0 (Linux; Android 14) Chrome/120.0 Safari/537.36'},
    ])('does not hint for installed apps or other browsers: %j', ({userAgent, ...mode}) => {
        vi.stubGlobal('navigator', {userAgent, maxTouchPoints: 0, standalone: 'standalone' in mode && mode.standalone})
        vi.stubGlobal('matchMedia', () => ({matches: 'displayMode' in mode && mode.displayMode}))
        expect(needsHomeScreenInstall()).toBe(false)
    })
})
