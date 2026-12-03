const { readFileSync } = require('node:fs');
const vm = require('node:vm');
const assert = require('node:assert/strict');
const { test } = require('node:test');
const html = readFileSync(__dirname + '/index.html', 'utf8');
const script = html.match(/<script>([\s\S]*?)<\/script>/)[1].split(/\/\/ Init\r?\n/)[0];
function harness(fetch, fastTimeout = false) {
  const elements = {};
  const context = vm.createContext({
    fetch, AbortController, console, Date,
    setTimeout: fastTimeout ? callback => setTimeout(callback, 1) : setTimeout, clearTimeout,
    localStorage: { getItem: key => key === 'gc_lang' ? 'en' : null },
    document: { getElementById: id => elements[id] ||= { textContent: '', style: {} } },
  });
  vm.runInContext(script, context);
  return { run: code => vm.runInContext(code, context), elements };
}
const index = month => ({ bulletins: [{ year: 2026, month }], updated_at: '2026-12-01T12:00:00Z' });
const response = data => ({ ok: true, json: async () => data });

test('API timeout falls back to the static snapshot', async () => {
  const h = harness((url, {signal}) => url.startsWith('data/') ? Promise.resolve(response(index(12))) :
    new Promise((_, reject) => signal.addEventListener('abort', () => reject(new Error('timeout')))), true);
  await h.run('loadIndex()');
  assert.equal(h.run('DATA.origin'), 'static');
  assert.equal(h.run('DATA.index.bulletins[0].month'), 12);
});
test('invalid API data falls back, both failed sources reject', async () => {
  const h = harness(async url => response(url.startsWith('data/') ? index(12) : {}));
  await h.run('loadIndex()');
  assert.equal(h.run('DATA.origin'), 'static');
  await assert.rejects(harness(async () => { throw new Error('offline'); }).run('loadIndex()'), /offline/);
});
test('a healthy but old API does not hide a newer snapshot', async () => {
  const h = harness(async url => response(index(url.startsWith('data/') ? 12 : 9)));
  await h.run('loadIndex()');
  assert.equal(h.run('DATA.index.bulletins[0].month'), 12);
  assert.equal(h.run('DATA.origin'), 'static');
});
test('stale detection uses New York month at UTC boundaries', () => {
  const h = harness();
  assert.equal(h.run('bulletinIsStale({year:2026,month:11},new Date("2026-12-01T02:00:00Z"))'), false);
  assert.equal(h.run('bulletinIsStale({year:2026,month:11},new Date("2026-12-01T06:00:00Z"))'), true);
});
test('the UI discloses stale data and community archive provenance', () => {
  const h = harness();
  h.run('DATA.index={bulletins:[{year:2020,month:9}]};DATA.origin="static";DATA.bulletins["2020_09"]={source:{type:"community_archive"}};renderVersionBadge();');
  assert.match(h.elements['data-warning'].textContent, /out of date/);
  assert.match(h.elements['data-warning'].textContent, /community archive/);
  assert.equal(h.elements['data-warning'].style.display, 'block');
});

test('an old USCIS choice is not presented as the latest month selection', async () => {
  const h = harness(async () => response({ month: '2026-09', employment: 'A', family: 'B' }));
  h.run('DATA.index={bulletins:[{year:2026,month:12}]}');
  await h.run('renderUscisNote({category:"EB4"})');
  assert.match(h.elements['uscis-note'].textContent, /not been verified/);
});

test('fiscal reset countdown wraps after October instead of becoming negative', () => {
  const h = harness();
  for (const [month, expected] of [[8,2],[9,1],[10,12],[11,11],[12,10],[1,9]]) {
    assert.equal(h.run(`monthsToFyReset(${month})`), expected);
  }
});

test('priority date accepts compact, ISO and real Gregorian leap days', () => {
  const h = harness();
  for (const [raw, expected] of [['20241209','2024-12-09'],[' 20241209 ','2024-12-09'],
    ['2024-12-09','2024-12-09'],['20240229','2024-02-29'],['20000229','2000-02-29'],
    ['00010101','0001-01-01'],['99991231','9999-12-31'],['','']]) {
    assert.equal(h.run(`normalizePriorityDate(${JSON.stringify(raw)})`), expected);
  }
});

test('priority date rejects impossible days and incomplete or ambiguous input', () => {
  const h = harness();
  for (const raw of ['20230229','20240230','19000229','21000229','20241301','20240001',
    '20240100','00000101','2024120','202412090','2024-1-9','12/09/2024','abc','２０２４１２０９']) {
    assert.equal(h.run(`normalizePriorityDate(${JSON.stringify(raw)})`), null, raw);
  }
});
