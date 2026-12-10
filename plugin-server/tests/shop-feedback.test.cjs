'use strict';

const test = require('node:test');
const assert = require('node:assert/strict');
const { summary, reviews } = require('../public/shop/shop-feedback.js');
const catalog = require('../public/shop/catalog.json');

const groups = new Map();
for (const sku of catalog) {
  const key = sku.family || sku.id;
  if (!groups.has(key)) groups.set(key, []);
  groups.get(key).push(sku);
}

test('each style’s complete feed agrees with its histogram, dates and sales total', () => {
  const today = new Date().toISOString().slice(0, 10);
  for (const [key, group] of groups) {
    const stats = summary(group);
    const entries = reviews(group, {limit: stats.count});
    assert.equal(entries.length, stats.count, key);
    assert.ok(stats.sold >= stats.count, key);
    assert.equal(new Set(entries.map(r => r.id)).size, stats.count, key);
    assert.equal(new Set(entries.map(r => r.author)).size, stats.count, 'duplicate review handle in ' + key);
    assert.equal(new Set(entries.map(r => r.text)).size, stats.count, 'duplicate review text in ' + key);
    const histogram = [0, 0, 0, 0, 0];
    let previousDate = today;
    for (const row of entries) {
      assert.ok(Number.isInteger(row.stars) && row.stars >= 1 && row.stars <= 5, key);
      assert.match(row.date, /^\d{4}-\d{2}-\d{2}$/);
      assert.ok(row.date <= previousDate, key);
      assert.ok(row.author && row.text && !/模拟|示例/.test(row.text), key);
      histogram[row.stars - 1]++;
      previousDate = row.date;
    }
    assert.deepEqual(histogram, stats.stars, key);
    const total = histogram.reduce((sum, n, index) => sum + n * (index + 1), 0);
    assert.equal(Number((total / stats.count).toFixed(1)), stats.average, key);
  }
});

test('popular style has stable disjoint pages and filter counts, even across a variant change', () => {
  const group = Array.from(groups.values()).filter(g => g.length > 1)
    .sort((a, b) => summary(b).count - summary(a).count)[0];
  const rotated = [...group.slice(1), group[0]];
  const stats = summary(group);
  assert.ok(stats.count >= 80);
  assert.deepEqual(summary(rotated), stats);
  const all = reviews(group, {limit: stats.count});
  assert.deepEqual(reviews(rotated, {limit: stats.count}), all);
  assert.ok(all.every(r => group.some(item => r.variant === item.option)));
  for (let stars = 0; stars <= 5; stars++) {
    const expected = all.filter(r => !stars || r.stars === stars);
    const actual = [];
    for (let offset = 0; offset < expected.length; offset += 4) {
      actual.push(...reviews(rotated, {stars, offset, limit: 4}));
    }
    assert.deepEqual(actual, expected);
    assert.deepEqual(reviews(group, {stars, offset: expected.length, limit: 4}), []);
  }
  assert.deepEqual(reviews([], {limit: 4}), []);
  assert.deepEqual(reviews(group, {limit: 0}), []);
  assert.deepEqual(reviews(group, {stars: 6}), []);
});

test('camp light, swim goggles, phone pouch and beach towel are reviewed for their intended use', () => {
  const examples = [
    ['可充电桌灯', /光|灯|照明|照到|开起来|不亮/],
    ['透明镜片游泳镜', /镜片|泳道|眼眶|鼻梁|泳池/],
    ['透明窗防水手机袋', /手机|厚壳|裸机|封口|透明窗/],
    ['速干沙滩巾', /毛巾|手感|晾|擦|摊开|皮肤/],
    ['陶瓷手冲滤杯', /冲泡|泡一杯|茶水角/],
    ['鹅颈手冲壶', /冲泡|泡一杯|茶水角/],
    ['竹编茶盘', /冲泡|泡一杯|茶水角/],
    ['隔热烤箱手套', /空盘|指尖|手指|手型|烤盘/],
    ['倾角小型观景鱼缸', /水族|缸边|鱼缸/],
  ];
  for (const [name, vocabulary] of examples) {
    const item = catalog.find(p => p.title.includes(name));
    const all = reviews(groups.get(item.family || item.id), {limit: 150}).map(r => r.text).join(' ');
    assert.match(all, vocabulary);
    assert.doesNotMatch(all, /常走的路线|常去的路线|收拾装备|轻装|按两个人吃饭的量还行/);
  }
});

test('a small print family draws distinct experiences across four- and five-star reviews', () => {
  const product = catalog.find(p => p.id === 2100000136510);
  const first = reviews(groups.get(product.family), {limit: 2});
  const sentences = first.map(row => new Set(row.text.split('。').filter(Boolean)));
  assert.equal(first.length, 2);
  assert.ok([...sentences[0]].every(s => !sentences[1].has(s)));
});

test('forum-style complaints are occasional, relevant low-star voices throughout the catalog', () => {
  let negative = 0;
  let outspoken = 0;
  const departments = new Set();
  const vocabulary = new Set();
  for (const group of groups.values()) {
    const stats = summary(group);
    negative += stats.stars[0] + stats.stars[1];
    const matching = reviews(group, {limit: stats.count}).filter(entry => entry.tone === 'forum');
    assert.ok(matching.length <= 1, group[0].title);
    for (const entry of matching) {
      assert.ok(entry.stars <= 2);
      outspoken++;
      vocabulary.add(entry.text);
      if (group[0].department) departments.add(group[0].department);
    }
  }
  assert.ok(outspoken / negative >= 0.04 && outspoken / negative <= 0.12);
  assert.ok(departments.size >= 10);
  assert.ok(vocabulary.size >= 45);
});

test('catalog review pages mix short verdicts and more detailed accounts without generic opening lines', () => {
  let brief = 0;
  let detailed = 0;
  let total = 0;
  let solo = 0;
  let front = 0;
  // Fixed selection across all parts of the catalog, including less visible styles.
  Array.from(groups.values()).filter((_, index) => index % 17 === 0).forEach(group => {
    const rows = reviews(group, {limit: 150});
    for (const [index, row] of rows.entries()) {
      total++;
      if (row.text.length <= 15) brief++;
      if (row.text.length >= 42) detailed++;
      assert.doesNotMatch(row.text, /购物体验非常满意|纠结了一阵才决定选这款|选的时候我也问过家里人的意见/);
      if (index < 4) {
        front++;
        if ((row.text.match(/[。！？!?]/g) || []).length <= 1) solo++;
      }
    }
  });
  assert.ok(brief / total > 0.10 && detailed / total > 0.02);
  assert.ok(solo / front > 0.42 && solo / front < 0.94);
});

test('later pages rotate their opening sentences and avoid the same remarks in a different order', () => {
  const hot = Array.from(groups.values()).filter(group => summary(group).count >= 80);
  for (const group of hot.filter((_, index) => index % 7 === 0)) {
    const all = reviews(group, {limit: summary(group).count});
    for (let stars = 0; stars <= 5; stars++) {
      const rows = stars ? all.filter(row => row.stars === stars) : all;
      for (let i = Math.ceil(rows.length / 8) * 4; i < rows.length; i += 4) {
        const page = rows.slice(i, i + 4);
        const pieces = page.map(row => row.text.split(/[。！？!?…～]/).filter(Boolean));
        assert.equal(new Set(pieces.map(parts => parts[0])).size, page.length, group[0].title);
        assert.equal(new Set(pieces.map(parts => parts.sort().join('|'))).size, page.length, group[0].title);
      }
    }
  }
});

test('catalog repricing preserves the observed sales and review distribution', () => {
  const original = require('node:vm').runInNewContext(
    require('node:fs').readFileSync(require.resolve('../public/shop/shop-feedback.js'), 'utf8') + ';window.ShopFeedback',
    {window: {}},
  );
  for (const group of groups.values()) {
    if (group[0].deliveryType === 'official') continue;
    const base = group.map(({priceBasis, ...item}) => ({...item, price: priceBasis}));
    assert.equal(JSON.stringify(summary(group)), JSON.stringify(original.summary(base)));
  }
});
