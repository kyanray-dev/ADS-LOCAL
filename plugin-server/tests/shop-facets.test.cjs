'use strict';

const { test, before } = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');

const ref = '12345678-abcd-4abc-a987-112233445566';
const location = new URL('http://localhost/shop/?ref=' + ref + '&min=0');
const catalog = [
  { id: 1, family: 'mug', brand: 'Stone & Beam', price: 20, featured: true },
  { id: 2, family: 'mug', brand: 'Stone & Beam', price: 19.99 },
  { id: 3, specs: { 品牌: 'Amazon Brand - AmazonBasics' }, price: 20, edition: 'discovery' },
  { id: 4, specs: { 原始商品品牌: 'Unknown' }, price: 19.99 },
  { id: 5, department: '家居生活', collection: '布艺', brand: 'Stone & Beam', price: 19.99 },
].map(product => ({ department: '厨房餐饮', collection: '随行杯', title: '商品 ' + product.id, ...product }));
const main = { dataset: {}, addEventListener() {}, setAttribute() {}, querySelector: () => null };
const page = vm.createContext({
  URL, location, clearTimeout,
  document: { querySelector: () => main, querySelectorAll: () => [], addEventListener() {} },
  window: { addEventListener() {}, COASTFIELD_NAVIGATION: [
    { label: '厨具餐具', collections: ['随行杯'] }, { label: '家居日用', collections: ['布艺'] },
  ], ShopFeedback: { summary: ([item]) => ({ average: item.id === 3 ? 3.5 : 4.5, count: 2, sold: 3 }) } },
  fetch: async () => ({ ok: true, json: async () => catalog }),
});
before(async () => {
  vm.runInContext(fs.readFileSync(require.resolve('../public/shop/shop.js'), 'utf8'), page);
  await new Promise(resolve => setImmediate(resolve));
  assert.match(main.innerHTML, /id="catalog-title"/, 'a filter-only URL must render the catalog');
});
const filters = query => page.catalogFilters(new URLSearchParams(query));
const ids = query => Array.from(page.catalogResults(filters(query)), product => product.id);

test('shopping categories filter by their collections and combine with SKU price and brand constraints', () => {
  assert.deepEqual(ids('category=家居日用'), [5]);
  assert.deepEqual(ids('category=厨具餐具&max=19.99'), [2, 4]);
  assert.deepEqual(ids('category=家居日用&category=厨具餐具&brand=Stone+%26+Beam'), [1, 5]);
  assert.deepEqual(ids('category=家居日用&department=厨房餐饮'), []);
  const { facets } = page.catalogResults(filters('category=家居日用'), true);
  assert.equal(facets.collection.has('随行杯'), false);
  assert.equal(facets.category.get('厨具餐具').size, 3);
});

test('filters individual SKUs by inclusive decimal prices before choosing a style', () => {
  assert.deepEqual(ids('department=厨房餐饮&min=19.99&max=19.99'), [2, 4]);
  assert.deepEqual(ids('department=厨房餐饮&min=20&max=20'), [1, 3]);
  assert.deepEqual(ids('department=厨房餐饮&min=20&max=19.99'), []);
  assert.equal(filters('min=0').min, '0');
  assert.equal(filters('max=19.999').max, '');
  assert.equal(filters('min=-1').min, '');
});

test('multiple brands form a union and survive sorting, pagination and attribution', () => {
  const state = filters('brand=Stone+%26+Beam&brand=AmazonBasics&sort=low&department=厨房餐饮');
  assert.deepEqual(Array.from(page.catalogResults(state), p => p.id), [2, 3]);
  const url = new URL(page.shopUrl({ ...state, page: 2 }, 'catalog'), location);
  assert.deepEqual(url.searchParams.getAll('brand'), ['Stone & Beam', 'Amazon Basics']);
  assert.equal(url.searchParams.get('sort'), 'low');
  assert.equal(url.searchParams.get('ref'), ref);
  assert.equal(url.searchParams.get('page'), '2');
  assert.deepEqual(ids('brand=Stone+%26+Beam&brand=AmazonBasics&department=厨房餐饮&rating=4'), [1]);
  assert.deepEqual(ids('brand=Stone+%26+Beam&brand=AmazonBasics&edition=discovery'), [3]);
});

test('facet counts group styles, omit unknown brands and keep alternatives selectable', () => {
  const { count, facets } = page.catalogResults(filters('brand=AmazonBasics&department=厨房餐饮'), true);
  assert.equal(count, 1);
  assert.equal(facets.brand.get('Stone & Beam').size, 1);
  assert.equal(facets.brand.get('Amazon Basics').size, 1);
  assert.equal(facets.brand.has('Unknown'), false);
  assert.equal(facets.department.has('家居生活'), false);
  const allPrices = page.catalogResults(filters('department=厨房餐饮&max=19.99'), true).facets.price;
  assert.equal(allPrices.get('0').size, 2);
  assert.equal(allPrices.get('1').size, 2);
});
