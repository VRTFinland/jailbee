import {effectScope} from "vue"
import {expect, it} from "vitest"
import {useAnswerSets} from "./composables/useAnswerSets"
import {hasUnsentWork} from "./reloadDrafts"

it("guards edited answer drafts until they are discarded", () => {
    const scope = effectScope()
    const state = scope.run(() => useAnswerSets(
        () => ({prefix: "repo", agent: "claude", session: "one"}),
        () => [{id: "question", text: "❓ **Q1** - **Pick**: Choose.\na) One\nb) Two"}],
    ))!
    expect(hasUnsentWork.value).toBe(false)
    state.updateAnswers([{value: "b", note: ""}])
    expect(hasUnsentWork.value).toBe(true)
    state.dismiss()
    expect(hasUnsentWork.value).toBe(false)
    scope.stop()
})
