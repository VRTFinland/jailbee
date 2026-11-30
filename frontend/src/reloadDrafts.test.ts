import {effectScope} from "vue"
import {expect, it, vi} from "vitest"
import {useAnswerSets} from "./composables/useAnswerSets"
import {hasUnsentWork} from "./reloadDrafts"

it("guards answer edits browser storage could not keep, until they are discarded", () => {
    const scope = effectScope()
    const state = scope.run(() => useAnswerSets(
        () => ({prefix: "repo", agent: "claude", session: "one"}),
        () => [{id: "question", text: "❓ **Q1** - **Pick**: Choose.\na) One\nb) Two"}],
    ))!
    expect(hasUnsentWork.value).toBe(false)
    state.updateAnswers([{value: "a", note: "kept in storage"}])
    expect(hasUnsentWork.value).toBe(false)
    const refuse = vi.spyOn(Storage.prototype, "setItem").mockImplementation(() => { throw new Error("quota") })
    try {
        state.updateAnswers([{value: "b", note: "storage is full"}])
        expect(hasUnsentWork.value).toBe(true)
        state.dismiss()
        expect(hasUnsentWork.value).toBe(false)
    } finally {
        refuse.mockRestore()
        scope.stop()
    }
})
