'use strict';

const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const script = fs.readFileSync(require.resolve('../public/shop/shop-services.js'), 'utf8');

function storage() {
  const map = new Map();
  return {
    get length() { return map.size; },
    key: n => [...map.keys()][n] ?? null,
    getItem: k => map.get(k) ?? null,
    setItem: (k, v) => map.set(k, String(v)),
  };
}

function tools() {
  let blob, link;
  const window = {};
  vm.runInNewContext(script, {
    window, Blob, setTimeout() {},
    URL: { createObjectURL(file) { blob = file; return 'blob:fixture'; } },
    document: {createElement() { return link = {click() {}, remove() {}}; }, body: { append() {} }},
  });
  return { api: window.ShopServices, file: () => blob.text(), name: () => link.download };
}

test('digital downloads accumulate across independent orders and retries are idempotent', () => {
  const {api} = tools();
  const db = storage();
  const start = Date.UTC(2026,0,1);
  const first = {at:start, resources:['menu-week']};
  const second = {at:start, resources:['study-focus']};
  api.deliver(db, 'second', second);
  api.deliver(db, 'first', first);
  api.deliver(db, 'first', first);
  assert.equal(db.length, 2);
  assert.deepEqual(Array.from(api.library(db).available, r => r.key), ['menu-week', 'study-focus']);
});

test('all entitled files download with native file formats and runnable offline scripts', async () => {
  const {api,file,name} = tools();
  const db = storage();
  assert.equal(api.download(db,'study-focus'), false);
  api.deliver(db, 'order', {at:Date.now(), resources:['menu-week','budget-ledger','travel-plan','study-focus','plant-calendar']});
  const {available} = api.library(db);
  assert.equal(available.length, 5);
  for (const {key, format} of available) {
    assert.equal(api.download(db,key), true);
    const contents = await file();
    assert.ok(name().endsWith('.' + format.toLowerCase()));
    if (format === 'CSV') {
      assert.match(contents, /SUM\(/);
      assert.ok(contents.split('\r\n').length >= 25);
    } else {
      assert.match(contents, /<!doctype html>/i);
      if (key !== 'menu-week') {
        const js = contents.match(/<script>([\s\S]+)<\/script>/)[1];
        assert.doesNotThrow(() => new vm.Script(js));
      }
    }
  }
});

test('mixed checkout preserves attribution, fulfils digital lines only and recovers a frozen order', async () => {
  const catalog = [
    ...JSON.parse(fs.readFileSync(require.resolve('../shop_services.json'))),
    {id:130, title:'大米', department:'食品饮料', collection:'米面粮油', price:12},
    {id:131, title:'品牌会员', department:'数字服务', collection:'音乐会员', price:null, deliveryType:'official',
      official:{brand:'品牌', url:'https://example.com/subscribe'}, keywords:['品牌会员']},
  ].map(p => ({image:'/shop/images/item.webp', ...p}));
  const eligible = 'aaaaaaaa-bbbb-4ccc-8ddd-eeeeeeeeeeee';
  const localStorage = storage(), sessionStorage = storage();
  const reported = [];
  const node = {dataset:{}, classList:{add(){},remove(){}}, setAttribute(){}, addEventListener(){}, querySelector(){return null;}, removeAttribute(){}};
  const context = vm.createContext({
    URL, Blob, clearTimeout, setTimeout, Date, crypto:require('node:crypto').webcrypto, localStorage, sessionStorage,
    window:{addEventListener(){}, ShopFeedback:null}, location:new URL('https://shop.kyan.uno/shop/'),
    document:{querySelector(){return node;}, querySelectorAll(){return [];}, addEventListener(){}},
    fetch:async (url, init) => { if (init?.body) reported.push(JSON.parse(init.body)); return {ok:true,json:async()=>catalog}; },
  });
  vm.runInContext(script, context);
  vm.runInContext(fs.readFileSync(require.resolve('../public/shop/shop.js'),'utf8'), context);
  await new Promise(resolve => setImmediate(resolve));
  const partner = vm.runInContext('detailPage(store.byId.get(131))',context);
  assert.match(partner,/data-official-id="131" href="https:\/\/example.com\/subscribe"/);
  assert.match(partner,/前往品牌开通/);
  assert.match(partner,/查看官方价/);
  assert.doesNotMatch(partner,/data-action="(?:buy-now|add)"|>¥<|>数量</);
  assert.equal(vm.runInContext('addToBag(131,1)',context),false);
  assert.equal(vm.runInContext('officialUrl({deliveryType:"official", official:{url:"http://example.com/"}})',context),'');
  context.range = new URLSearchParams('max=3.9');
  assert.ok(!vm.runInContext('catalogResults(catalogFilters(range)).map(p=>p.id)',context).includes(131));
  for (const sort of ['high','low']) {
    context.order = new URLSearchParams({sort});
    assert.equal(vm.runInContext('catalogResults(catalogFilters(order)).at(-1).id',context),131);
  }
  vm.runInContext("bag.push({key:'stale-external',id:131,ref:null,quantity:1})",context);
  assert.equal(vm.runInContext('activeLines().length',context),0);
  vm.runInContext("bag.pop(); directCheckoutLine={id:131,quantity:1}; bagView='checkout'; placeOrder(); directCheckoutLine=null;",context);
  assert.equal(reported.filter(e=>e.event==='purchase').length,0);
  context.ref = eligible;
  const checkout = `bag.push({key:'rice',id:130,ref,quantity:1},
    {key:'menu',id:52002,ref,quantity:1}); bagView='checkout'; placeOrder();`;
  vm.runInContext(checkout, context);
  await new Promise(resolve => setImmediate(resolve));
  assert.equal(vm.runInContext('bag.length',context),0);
  const receipt = JSON.parse(sessionStorage.getItem('coastfield.shop.v1.receipt'));
  assert.ok(receipt.digital);
  assert.equal(receipt.total, 12+3.9);
  assert.equal(receipt.count,2);
  assert.match(node.innerHTML,/我的数字服务/);
  const access = context.window.ShopServices.library(localStorage);
  assert.deepEqual(Array.from(access.available, r => r.key), ['menu-week']);
  const purchase = reported.find(e=>e.event==='purchase');
  assert.equal(purchase.tracking_id,eligible);
  assert.deepEqual(purchase.items,[{product_id:130,quantity:1},{product_id:52002,quantity:1}]);

  // A pending session restored after the entitlement write reuses the same order id.
  const key = localStorage.key(0);
  context.frozen = {id:key.split('.').at(-1),events:[purchase],receipt,lines:[],delivery:JSON.parse(localStorage.getItem(key))};
  vm.runInContext('completeOrder(frozen)',context);
  assert.equal(localStorage.length,1);
  assert.equal(context.window.ShopServices.library(localStorage).available.length,1);
});
