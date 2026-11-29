/** iPad desktop mode identifies as macOS, but still requires an installed web app. */
export function needsHomeScreenInstall(): boolean {
    const ua = navigator.userAgent
    const ios = /iPad|iPhone|iPod/.test(ua) || (/Macintosh/.test(ua) && navigator.maxTouchPoints > 1)
    const safari = /Safari\//.test(ua) && !/CriOS|FxiOS|EdgiOS|OPiOS/.test(ua)
    const standalone = (navigator as Navigator & {standalone?: boolean}).standalone === true
        || (typeof matchMedia === 'function' && matchMedia('(display-mode: standalone)').matches)
    return ios && safari && !standalone
}
