import assert from 'node:assert/strict';
import test from 'node:test';

import { buildErrorPresentation } from '../src/lib/errorPresentation.ts';

test('production presentation never exposes raw exception data', () => {
  const raw = new Error('provider failed with secret-key and /private/local/path');
  const presentation = buildErrorPresentation(raw, false);

  assert.equal(presentation.title, '页面暂时无法显示');
  assert.equal(presentation.diagnostics, undefined);
  assert.doesNotMatch(presentation.message, /secret-key|private\/local/);
});

test('development presentation retains diagnostics for local debugging', () => {
  const raw = new Error('development-only detail');
  const presentation = buildErrorPresentation(raw, true);

  assert.match(presentation.diagnostics ?? '', /development-only detail/);
});

test('non-error values are handled without reflecting their content', () => {
  const presentation = buildErrorPresentation('sensitive raw value', true);
  assert.equal(presentation.diagnostics, undefined);
  assert.doesNotMatch(presentation.message, /sensitive raw value/);
});
