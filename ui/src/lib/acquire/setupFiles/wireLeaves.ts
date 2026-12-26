/**
 * Every member a test's configure request may carry, as dotted paths with `*` for a list's item,
 * read from the wire's own types. For tests: a member added to a type is found here without being
 * listed anywhere.
 */
import { resolve } from 'node:path';
import ts from 'typescript';

export function wireLeaves(files: Record<string, { file: string; type: string }>): Record<string, string[]> {
	const root = resolve(process.cwd(), process.cwd().endsWith('ui') ? 'src/lib/protocol' : 'ui/src/lib/protocol');
	const paths = Object.values(files).map((f) => resolve(root, f.file));
	const program = ts.createProgram(paths, { strict: true, noEmit: true, skipLibCheck: true, target: ts.ScriptTarget.ES2022, module: ts.ModuleKind.ESNext, moduleResolution: ts.ModuleResolutionKind.Bundler });
	const checker = program.getTypeChecker();
	const plain = ts.TypeFlags.StringLike | ts.TypeFlags.NumberLike | ts.TypeFlags.BooleanLike | ts.TypeFlags.Null | ts.TypeFlags.Undefined | ts.TypeFlags.Unknown | ts.TypeFlags.Any;
	const walk = (type: ts.Type, path: string[], out: Set<string>): void => {
		if (path.length > 10) return;
		if (type.isUnion()) {
			const objects = type.types.filter((t) => !(t.flags & plain));
			if (!objects.length) out.add(path.join('.'));
			for (const t of objects) walk(t, path, out);
			return;
		}
		if (type.flags & plain) return void out.add(path.join('.'));
		if (checker.isTupleType(type) || checker.isArrayType(type)) {
			const items = checker.getTypeArguments(type as ts.TypeReference);
			for (const item of items) {
				const leaf = item.flags & plain || (item.isUnion() && item.types.every((t) => t.flags & plain)) || checker.isArrayType(item) || checker.isTupleType(item);
				if (leaf) out.add(path.join('.'));
				else walk(item, [...path, '*'], out);
			}
			return;
		}
		const members = checker.getPropertiesOfType(type);
		if (!members.length) return void out.add(path.join('.'));
		for (const m of members) walk(checker.getTypeOfSymbol(m), [...path, m.name], out);
	};
	return Object.fromEntries(
		Object.entries(files).map(([module, { file, type }]) => {
			const source = program.getSourceFile(resolve(root, file))!;
			const found = checker.getExportsOfModule(checker.getSymbolAtLocation(source)!).find((s) => s.name === type);
			if (!found) throw new Error(`${file} has no ${type}`);
			const out = new Set<string>();
			walk(checker.getDeclaredTypeOfSymbol(found), [], out);
			return [module, [...out].sort()];
		})
	);
}
