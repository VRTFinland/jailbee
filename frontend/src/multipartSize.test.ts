// @vitest-environment node
import {expect, it, vi} from "vitest"
import {formTextSize, multipartSize} from "./multipartSize"

// Node's own FormData and File serialize as a browser's do; jsdom's lose the content.
// The shared setup clears a storage this environment lacks.
vi.stubGlobal("localStorage", {clear() {}})

it("equals the serialized form, without serializing the files", async () => {
    const files = [new File(["abc"], "a.txt", {type: "text/plain"}), new File(["x".repeat(5000)], "vidéo \"1\".mp4", {type: "video/mp4"})]
    const text = "é\nline"
    const form = new FormData()
    form.append("text", text)
    for (const file of files) form.append("files", file)
    const real = (await new Request("http://localhost/", {method: "POST", body: form}).blob()).size
    const serialized = vi.spyOn(Request.prototype, "blob")
    expect(await multipartSize(files) + formTextSize(text)).toBe(real)
    expect((await serialized.mock.results[0].value as Blob).size).toBeLessThan(1000)
    serialized.mockRestore()
})
