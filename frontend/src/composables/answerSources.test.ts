import {describe, expect, it} from "vitest"
import type {RenderedEntry} from "../protocol"
import {answerMessages} from "./answerSources"

const questions = "❓ **Q1** - **Owner**: Who?"

describe("answerMessages", () => {
    it("keeps a tool-only assistant message an assistant source, not a reply that ends questions", () => {
        const entries = [
            {kind: "assistant", id: "a1", message_id: "m1", timestamp: null, model: "m", html: "", text: questions},
            {kind: "tool_call", id: "t1", message_id: "m2", timestamp: null},
        ] as unknown as RenderedEntry[]
        const messages = answerMessages(entries)
        expect(messages.map(({id, text, kind}) => ({id, text, kind}))).toEqual([
            {id: "m1", text: questions, kind: undefined},
            {id: "m2", text: "", kind: undefined},
        ])
    })
})
