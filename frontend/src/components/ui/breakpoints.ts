// The front page's phone width (#200), shared so its two phone behaviours never
// disagree: below it the container panel is a bottom sheet (Dialog's drawer needs
// 48rem) and a card folds its session pills to one plus "+N".

/** Below this viewport width the cards and their panel use the phone layout. */
export const CARD_PHONE_PX = 768
export const CARD_PHONE_QUERY = `(width < ${CARD_PHONE_PX}px)`
