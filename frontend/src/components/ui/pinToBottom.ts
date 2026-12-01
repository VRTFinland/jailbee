/** Close enough to the bottom that the reader still counts as following the output. */
const PIN_TOLERANCE = 4

export function isPinnedToBottom(box: {scrollTop: number; clientHeight: number; scrollHeight: number}): boolean {
    return box.scrollHeight - box.scrollTop - box.clientHeight <= PIN_TOLERANCE
}
