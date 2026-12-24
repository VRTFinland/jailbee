// @vitest-environment node
import {globSync, readFileSync} from "node:fs"
import {join} from "node:path"
import ts from "typescript"
import {afterEach, expect, it, vi} from "vitest"

vi.stubGlobal("localStorage", {clear() {}})
afterEach(() => {
    vi.unstubAllEnvs()
    vi.stubGlobal("localStorage", {clear() {}})
})

it.each(["", "NaN", "0", "9", "0x2", "0b1", "2_0e-1"])("warns and uses defaults for invalid test scale %j", async scale => {
    const warn = vi.spyOn(console, "warn").mockImplementation(() => {})
    try {
        vi.stubEnv("VITEST", "true")
        vi.stubEnv("JAILBEE_TEST_TIME_SCALE", scale)
        vi.resetModules()
        const {default: config} = await import("../vite.config")
        expect(config.test).toMatchObject({testTimeout: 5000, hookTimeout: 10000})
        expect(warn).toHaveBeenCalledOnce()
        expect(warn).toHaveBeenCalledWith(expect.stringContaining("JAILBEE_TEST_TIME_SCALE"))
    } finally {
        warn.mockRestore()
    }
})

it.each(["invalid", "2.5"])("ignores scale %j outside Vitest", async scale => {
    const warn = vi.spyOn(console, "warn").mockImplementation(() => {})
    try {
        vi.stubEnv("VITEST", undefined)
        vi.stubEnv("JAILBEE_TEST_TIME_SCALE", scale)
        vi.resetModules()
        const {default: config} = await import("../vite.config")
        expect(config.test).toMatchObject({testTimeout: 5000, hookTimeout: 10000})
        expect(warn).not.toHaveBeenCalled()
    } finally {
        warn.mockRestore()
    }
})

it.each([[undefined, 5000, 10000, 30000], [" +2.5e0 ", 12500, 25000, 75000], ["8", 40000, 80000, 240000]] as const)(
    "uses the run scale %s for test, hook and gallery budgets",
    async (scale, testTimeout, hookTimeout, galleryTimeout) => {
        vi.stubEnv("JAILBEE_TEST_TIME_SCALE", scale)
        vi.resetModules()
        const {default: config} = await import("../vite.config")
        expect(config.test).toMatchObject({testTimeout, hookTimeout, provide: {galleryTimeout}})
    },
)

const collectors = new Set(["it", "test", "describe", "suite"])
const hooks = new Set(["beforeAll", "afterAll", "beforeEach", "afterEach", "aroundAll", "aroundEach"])
const factories = new Set(["each", "for", "skipIf", "runIf", "extend"])

function fixedTimeouts(path: string, source: string): number[] {
    const file = ts.createSourceFile(path, source, ts.ScriptTarget.Latest)
    const imports = new Map<string, string>()
    const namespaces = new Set<string>()
    for (const statement of file.statements) {
        if (!ts.isImportDeclaration(statement) || !ts.isStringLiteral(statement.moduleSpecifier)
            || statement.moduleSpecifier.text !== "vitest") continue
        const bindings = statement.importClause?.namedBindings
        if (!bindings) continue
        if (ts.isNamespaceImport(bindings)) namespaces.add(bindings.name.text)
        else for (const {name, propertyName} of bindings.elements) {
            imports.set(name.text, (propertyName ?? name).text)
        }
    }

    function api(expr: ts.Expression): string | undefined {
        if (ts.isIdentifier(expr)) return imports.get(expr.text)
        if (ts.isPropertyAccessExpression(expr)) {
            if (ts.isIdentifier(expr.expression) && namespaces.has(expr.expression.text)) return expr.name.text
            return api(expr.expression)
        }
        const factory = ts.isCallExpression(expr) ? expr.expression
            : ts.isTaggedTemplateExpression(expr) ? expr.tag : undefined
        if (factory && ts.isPropertyAccessExpression(factory) && factories.has(factory.name.text)) {
            return api(factory.expression)
        }
    }

    function numeric(expr: ts.Expression | undefined): boolean {
        if (!expr) return false
        if (ts.isParenthesizedExpression(expr) || ts.isAsExpression(expr) || ts.isSatisfiesExpression(expr)) {
            return numeric(expr.expression)
        }
        if (ts.isBinaryExpression(expr)) {
            switch (expr.operatorToken.kind) {
                case ts.SyntaxKind.PlusToken:
                case ts.SyntaxKind.MinusToken:
                case ts.SyntaxKind.AsteriskToken:
                case ts.SyntaxKind.SlashToken:
                case ts.SyntaxKind.PercentToken:
                case ts.SyntaxKind.AsteriskAsteriskToken:
                    return numeric(expr.left) && numeric(expr.right)
            }
        }
        return ts.isNumericLiteral(expr) || (ts.isPrefixUnaryExpression(expr)
            && (expr.operator === ts.SyntaxKind.PlusToken || expr.operator === ts.SyntaxKind.MinusToken)
            && numeric(expr.operand))
    }

    function unparenthesize(expr: ts.Expression): ts.Expression {
        while (ts.isParenthesizedExpression(expr)) expr = expr.expression
        return expr
    }

    function isTimeoutKey(name: ts.PropertyName): boolean {
        if (ts.isComputedPropertyName(name)) {
            const key = unparenthesize(name.expression)
            return ts.isStringLiteralLike(key) && key.text === "timeout"
        }
        return (ts.isIdentifier(name) || ts.isStringLiteral(name)) && name.text === "timeout"
    }

    function hasFixedTimeout(options: ts.Expression | undefined): boolean {
        if (!options) return false
        const literal = unparenthesize(options)
        return ts.isObjectLiteralExpression(literal) && literal.properties.some(prop =>
            ts.isPropertyAssignment(prop) && isTimeoutKey(prop.name) && numeric(prop.initializer))
    }

    const lines: number[] = []
    function visit(node: ts.Node) {
        if (ts.isCallExpression(node)) {
            const called = api(node.expression)
            if (called && (collectors.has(called)
                ? hasFixedTimeout(node.arguments[1]) || numeric(node.arguments[2])
                : hooks.has(called) && numeric(node.arguments[1]))) {
                lines.push(file.getLineAndCharacterOfPosition(node.getStart(file)).line + 1)
            }
        }
        ts.forEachChild(node, visit)
    }
    visit(file)
    return lines
}

it.each([
    ['it', 'it("sample", {timeout: 60_000}, async () => {})'],
    ['it', 'it("sample", ({timeout: 60_000}), () => {})'],
    ['it', 'it("sample", (({timeout: 60_000})), () => {})'],
    ['it', 'it("sample", {[\'timeout\']: 60_000}, () => {})'],
    ['it', 'it("sample", ({[(("timeout"))]: 60_000}), () => {})'],
    ['it', 'it("sample", {[`timeout`]: 60_000}, () => {})'],
    ['test', 'test("sample", () => {}, 1e4)'],
    ['it', 'it("sample", () => {}, 60 * 1000)'],
    ['it', 'it("sample", {timeout: (30_000 + 30_000)}, () => {})'],
    ['describe', 'describe.skip("sample", {"timeout": 0}, () => {})'],
    ['it as check', 'check.each([1])("sample", {timeout: 10_000}, () => {})'],
    ['beforeEach', 'beforeEach(() => {}, 10_000)'],
])("rejects inline numeric Vitest timeouts: %s %s", (binding, call) => {
    expect(fixedTimeouts("sample.test.ts", `import {${binding}} from "vitest"\n${call}`)).toEqual([2])
})

it.each([
    'it("sample", {timeout: 2 * inject("galleryTimeout")}, () => {})',
    'it("sample", ({[("timeout")]: 2 * inject("galleryTimeout")}), () => {})',
    'it("sample", {[timeout]: 60_000}, () => {})',
    'it("sample", {["interval"]: 60_000}, () => {})',
    'it.each([5, 10])("sample %i", () => {})',
    'it("sample", () => vi.waitFor(ready, {timeout: 300, interval: 10}))',
    'custom("sample", {timeout: 300}, () => {})',
    '// it("sample", {timeout: 300}, () => {})',
])("does not mistake %s for a fixed Vitest timeout", call => {
    expect(fixedTimeouts("sample.test.ts", `import {it, vi} from "vitest"\n${call}`)).toEqual([])
})

it("does not give Vitest tests inline fixed numeric timeouts", () => {
    const root = import.meta.dirname
    const files = globSync("**/*.test.ts", {cwd: root}).sort()
    expect(files).toContain("views/GalleryView.samples.test.ts")
    const failures = files.flatMap(file => fixedTimeouts(file, readFileSync(join(root, file), "utf8"))
        .map(line => `${file}:${line}: use a scaled Vitest timeout`))
    expect(failures).toEqual([])
})
