import assert from 'node:assert/strict';
import { test } from 'node:test';
import { createRequire } from 'node:module';
import { existsSync } from 'node:fs';
import { join, dirname } from 'node:path';
import { fileURLToPath } from 'node:url';

const require = createRequire(import.meta.url);
const pkgDir = join(dirname(fileURLToPath(import.meta.url)), '..');
const { buildArgs, runTokenOpt } = require(join(pkgDir, 'nodes/TokenOpt/runner.js'));

// --------------------------------------------------------------------------- //
// buildArgs (pure unit tests)
// --------------------------------------------------------------------------- //
test('count builds count argv with --json', () => {
  assert.deepEqual(
    buildArgs({ operation: 'count', model: 'claude' }),
    ['count', '-', '--model', 'claude', '--json'],
  );
});

test('cost forwards compare and monthly queries', () => {
  const args = buildArgs({ operation: 'cost', compare: 'claude,gpt-4o', monthlyQueries: 500 });
  assert.ok(args.includes('--compare') && args.includes('claude,gpt-4o'));
  assert.ok(args.includes('--monthly-queries') && args.includes('500'));
});

test('compress auto routes to pipe', () => {
  const args = buildArgs({ operation: 'compress', mode: 'auto' });
  assert.equal(args[0], 'pipe');
  assert.ok(args.includes('--json') && args.includes('--quiet'));
});

test('compress doc maps backend and bibliography flags', () => {
  const args = buildArgs({
    operation: 'compress', mode: 'doc', backend: 'pymupdf', stripBibliography: true,
  });
  assert.deepEqual(args.slice(0, 3), ['compress', 'doc', '-']);
  assert.ok(args.includes('--backend') && args.includes('pymupdf'));
  assert.ok(args.includes('--strip-bibliography'));
});

test('compress code maps skeleton/rename/lang', () => {
  const args = buildArgs({
    operation: 'compress', mode: 'code', skeleton: true, rename: true, lang: 'python',
  });
  assert.ok(args.includes('--skeleton') && args.includes('--rename'));
  assert.ok(args.includes('--lang') && args.includes('python'));
});

test('compress transcript maps summary/ratio; generic maps ratio', () => {
  const t = buildArgs({ operation: 'compress', mode: 'transcript', summary: true, ratio: 0.5 });
  assert.ok(t.includes('--summary') && t.includes('--ratio') && t.includes('0.5'));
  const g = buildArgs({ operation: 'compress', mode: 'generic', ratio: 0.4 });
  assert.ok(g.includes('--ratio') && g.includes('0.4'));
});

test('useApi appends --api; defaults stay clean', () => {
  assert.ok(buildArgs({ operation: 'count', useApi: true }).includes('--api'));
  const plain = buildArgs({ operation: 'compress', mode: 'data' });
  assert.ok(!plain.includes('--api') && !plain.includes('--format'));
});

test('unknown operation throws', () => {
  assert.throws(() => buildArgs({ operation: 'nope' }), /Unknown operation/);
});

// --------------------------------------------------------------------------- //
// Integration with the REAL token-opt CLI (skipped if not installed)
// --------------------------------------------------------------------------- //
async function cliAvailable() {
  try {
    await runTokenOpt({ operation: 'count' }, 'ping');
    return true;
  } catch (e) {
    return !/was not found/.test(e.message);
  }
}
const HAVE_CLI = await cliAvailable();

test('integration: count returns token fields', { skip: !HAVE_CLI }, async () => {
  const res = await runTokenOpt({ operation: 'count', model: 'gpt-4o' }, 'halo dunia ini tes');
  assert.equal(typeof res.tokens, 'number');
  assert.ok(res.tokens > 0);
  assert.equal(typeof res.exact, 'boolean');
});

test('integration: compress data returns TOON and savings', { skip: !HAVE_CLI }, async () => {
  const payload = JSON.stringify({ rows: [{ a: 1, b: 'x' }, { a: 2, b: 'y' }, { a: 3, b: 'z' }] });
  const res = await runTokenOpt({ operation: 'compress', mode: 'data' }, payload);
  assert.match(res.output, /rows\[3\]\{a,b\}:/);
  assert.ok(res.before_tokens >= res.after_tokens);
  assert.equal(res.category, 'data');
});

test('integration: auto mode detects JSON via pipe', { skip: !HAVE_CLI }, async () => {
  const res = await runTokenOpt({ operation: 'compress', mode: 'auto' }, '{"k":[{"i":1},{"i":2}]}');
  assert.equal(res.category, 'data');
});

test('integration: invalid JSON surfaces a clean error', { skip: !HAVE_CLI }, async () => {
  await assert.rejects(
    () => runTokenOpt({ operation: 'compress', mode: 'data' }, 'not json {'),
    /exited with code 1.*invalid JSON/s,
  );
});

test('integration: cost --compare returns rows per model', { skip: !HAVE_CLI }, async () => {
  const res = await runTokenOpt({ operation: 'cost', compare: 'claude,gpt-4o' }, 'some text');
  assert.equal(res.rows.length, 2);
  assert.ok(res.rows.every((r) => typeof r.input_cost === 'number'));
});

test('missing executable gives an actionable message', async () => {
  await assert.rejects(
    () => runTokenOpt({ operation: 'count', executablePath: '/nonexistent/token-opt' }, 'x'),
    /was not found on this host/,
  );
});

// --------------------------------------------------------------------------- //
// Node class structure (uses real n8n-workflow when installed)
// --------------------------------------------------------------------------- //
test('TokenOpt node loads and exposes a sane description', () => {
  const { TokenOpt } = require(join(pkgDir, 'nodes/TokenOpt/TokenOpt.node.js'));
  const node = new TokenOpt();
  const d = node.description;
  assert.equal(d.name, 'tokenOpt');
  assert.deepEqual(d.inputs, ['main']);
  assert.deepEqual(d.outputs, ['main']);
  assert.equal(typeof node.execute, 'function');
  const opNames = d.properties.find((p) => p.name === 'operation').options.map((o) => o.value);
  assert.deepEqual(opNames.sort(), ['compress', 'cost', 'count']);
});

test('package.json n8n manifest points at real files', () => {
  const pkg = require(join(pkgDir, 'package.json'));
  assert.ok(pkg.keywords.includes('n8n-community-node-package'));
  for (const rel of pkg.n8n.nodes) {
    assert.ok(existsSync(join(pkgDir, rel)), `${rel} missing`);
  }
});
