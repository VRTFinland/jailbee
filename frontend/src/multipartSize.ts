/**
 * The bytes a multipart request with these files takes, before its text.
 *
 * Serializing the real form would copy every file into memory, so an empty file of the
 * same name and type stands in for each and the sizes are added.
 */
export async function multipartSize(files: File[]): Promise<number> {
    const form = new FormData()
    form.append('text', '')
    for (const file of files) form.append('files', new File([], file.name, {type: file.type}))
    const framing = (await new Request('http://localhost/', {method: 'POST', body: form}).blob()).size
    return files.reduce((total, file) => total + file.size, framing)
}

/** The bytes a form field's text takes: browsers send its line breaks as CRLF. */
export function formTextSize(text: string): number {
    return new TextEncoder().encode(text.replace(/\r\n|\r|\n/g, '\r\n')).length
}
