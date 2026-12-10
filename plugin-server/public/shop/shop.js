'use strict';

const main = document.querySelector('#main');
const bagDialog = document.querySelector('#bag-dialog');
const searchBox = document.querySelector('.shop-search');
const searchPanel = document.querySelector('.search-panel');
const suggestionList = document.querySelector('#suggestions');
const categoryNav = document.querySelector('#category-nav');
const categoryMenu = document.querySelector('#category-menu');
const searchInput = document.querySelector('#search-input');
const amount = new Intl.NumberFormat('zh-CN', { maximumFractionDigits: 2 });
const uuidPattern = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;
const pageSize = 24;
const isFileShop = location.protocol === 'file:' || document.documentElement?.hasAttribute('data-offline-shop') || Array.isArray(window.COASTFIELD_CATALOG);
const shopAssets = isFileShop ? './' : '/shop/';
const artworkImage = /(?:^|\/)images\/discovery\/(?:art|books)\//;
let lastRenderedUrl;
let newestEdition = 'discovery';
const store = { catalog: [], listings: [], byId: new Map(), families: new Map(), search: new Map(), departments: new Map(), loading: true };
const olderDepartments = {
  '随行数码': '数码家电', '日用器皿': '厨房餐饮', '咖啡茶事': '厨房餐饮', '厨房烘焙': '厨房餐饮',
  '家居织物': '家居生活', '家居收纳': '家居生活', '日常选物': '办公文创', '穿着配件': '服饰箱包',
  '摄影配件': '数码家电', '水上装备': '运动娱乐', '野外生活': '运动娱乐', '运动训练': '运动娱乐',
};
const boot = window.COASTFIELD_BOOT;
const categoryByCollection = new Map((boot?.navigation || window.COASTFIELD_NAVIGATION || [])
  .flatMap(({label, collections}) => collections.map(collection => [collection, label])));
const loadedParts = new Map();
const pendingParts = new Map();
const detailProducts = new Map();
let browseReady = false;
let searchReady = false;
let restoredItemsReady = false;
let restoration;
let renderToken = 0;
const sessionPrefix = 'coastfield.shop.v1.';
function readSession(key, fallback) {
  try {
    return JSON.parse(sessionStorage.getItem(sessionPrefix + key)) ?? fallback;
  } catch {
    return fallback;
  }
}
function saveSession(key, value) {
  try {
    sessionStorage.setItem(sessionPrefix + key, JSON.stringify(value));
  } catch {
    /* Keep this page usable with storage disabled. */
  }
}
const bag = readSession('bag', []);
let pendingOrder = readSession('pendingOrder', null);
let eventQueue = readSession('events', []);
let flushing = false;
let retryTimer;
let submitting = false;
let bagView = 'bag';
let directCheckoutLine;
let lastView = '';
let detailQuantity = 1;
let noticeTimer;

function uid() {
  if (crypto.randomUUID) return crypto.randomUUID();
  const bytes = crypto.getRandomValues(new Uint8Array(16));
  bytes[6] = (bytes[6] & 15) | 64;
  bytes[8] = (bytes[8] & 63) | 128;
  const hex = Array.from(bytes, (value) => value.toString(16).padStart(2, '0')).join('');
  return [hex.slice(0, 8), hex.slice(8, 12), hex.slice(12, 16), hex.slice(16, 20), hex.slice(20)].join('-');
}
function esc(value) {
  return String(value ?? '').replace(
    /[&<>"']/g,
    (ch) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' })[ch],
  );
}
function icon(name) {
  return /* HTML */ `<svg aria-hidden="true"><use href="#${name}" /></svg>`;
}
function price(value) {
  return `¥${amount.format(value)}`;
}
function itemPrice(item) {
  if (item.price == null) return '查看官方价';
  return price(item.price) + (item.deliveryType === 'official' ? ' / 月' : '');
}
function officialUrl(item) {
  if (item.deliveryType !== 'official') return '';
  try {
    const url = new URL(item.official.url);
    return url.protocol === 'https:' && !url.username && !url.password ? url.href : '';
  } catch { return ''; }
}
// A file URL can change its fragment without requesting another file. Keep repeated
// filter values in the query part of that fragment, just as HTTP routes do.
function readShopRoute(href = location.href) {
  const url = new URL(href, location.href);
  if (isFileShop && url.hash.startsWith('#/')) {
    const route = url.hash.slice(2);
    const queryAt = route.indexOf('?');
    url.search = queryAt < 0 ? '' : route.slice(queryAt);
    url.hash = queryAt < 0 ? route : route.slice(0, queryAt);
  }
  if (!isFileShop) {
    const sku = /^\/shop\/products\/(\d+)\/?$/.exec(url.pathname)?.[1];
    if (sku) url.searchParams.set('product', sku);
  }
  return url;
}
function routePath(url) {
  if (isFileShop) return '#/' + url.hash.slice(1) + url.search;
  const params = new URL(url.href).searchParams;
  const sku = params.get('product');
  let path = '/shop/';
  if (sku && /^\d+$/.test(sku)) {
    path += 'products/' + sku;
    params.delete('product');
  }
  const query = params.toString();
  return path + (query ? '?' + query : '') + url.hash;
}
function refFromUrl() {
  const ref = readShopRoute().searchParams.get('ref') || '';
  if (!uuidPattern.test(ref)) return '';
  return isFileShop ? ref.toLowerCase() : ref;
}
function shopUrl(params = {}, hash = '') {
  const url = new URL('/shop/', location.href);
  const ref = refFromUrl();
  if (ref) url.searchParams.set('ref', ref);
  for (const [key, value] of Object.entries(params)) {
    for (const entry of [].concat(value ?? [])) {
      if (entry !== '') url.searchParams.append(key, entry);
    }
  }
  url.hash = hash;
  return routePath(url);
}
function navigate(path, { state = null, scrollToTop = true } = {}) {
  const current = isFileShop ? location.hash : location.pathname + location.search + location.hash;
  if (path !== current) history.pushState(state, '', path);
  closeDialogs();
  renderPage();
  if (scrollToTop) window.scrollTo(0, 0);
}
function closeDialogs() {
  main.querySelector('#facet-dialog[open]')?.close();
  categoryNav.open = false;
  if (bagDialog.open) bagDialog.close();
  closeSearch();
}
function notice(message) {
  const target = document.querySelector('#notice');
  target.textContent = message;
  target.classList.add('show');
  clearTimeout(noticeTimer);
  noticeTimer = setTimeout(() => target.classList.remove('show'), 2400);
}
function activeLines() {
  return bag.filter(
    (line) => store.byId.has(line.id) && store.byId.get(line.id).deliveryType !== 'official' &&
      Number.isInteger(line.quantity) && line.quantity > 0,
  );
}
function saveBag() {
  saveSession('bag', bag);
  const count = activeLines().reduce((sum, line) => sum + line.quantity, 0);
  const badge = document.querySelector('#bag-count');
  badge.textContent = String(count);
  badge.dataset.hasItems = String(count > 0);
  document.querySelector('[data-action="bag"]').setAttribute('aria-label', `打开购物袋，${count} 件商品`);
}

async function postEvent(payload) {
  const response = await fetch('/api/ad-events', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(payload),
    keepalive: true,
  });
  if (!response.ok) {
    const error = new Error(`记录失败 (${response.status})`);
    error.permanent =
      response.status >= 400 && response.status < 500 && ![408, 429].includes(response.status);
    throw error;
  }
}
function flushOfflineEvents() {
  if (!restoredItemsReady || !eventQueue.length) return;
  clearTimeout(retryTimer);
  // Freeze the prices and time of every attribution share before attempting storage.
  const pending = [];
  for (const event of eventQueue) {
    try {
      event.offlineRecord ??= window.OfflineShopEvents.snapshot(event, store.byId);
      window.OfflineShopEvents.record(event.offlineRecord);
    } catch (error) {
      if (!error.permanent) pending.push(event);
    }
  }
  eventQueue = pending;
  saveSession('events', eventQueue);
  if (pending.length) retryTimer = setTimeout(flushEvents, 15000);
}
async function flushEvents() {
  if (location.protocol === 'file:') return flushOfflineEvents();
  if (flushing) return;
  flushing = true;
  clearTimeout(retryTimer);
  try {
    while (eventQueue.length) {
      try {
        await postEvent(eventQueue[0]);
      } catch (error) {
        if (!error.permanent) {
          retryTimer = setTimeout(flushEvents, 15000);
          break;
        }
      }
      eventQueue.shift();
      saveSession('events', eventQueue);
    }
  } finally {
    flushing = false;
  }
}
function track(event, productId, quantity = 1, ref = refFromUrl()) {
  if (!ref || (location.protocol === 'file:' && location.hash === '#analytics')) return;
  eventQueue.push({ tracking_id: ref, event, product_id: productId, quantity, event_id: uid() });
  saveSession('events', eventQueue);
  void flushEvents();
}
function trackOfficialLink(event) {
  if (event.defaultPrevented || event.button !== (event.type === 'auxclick' ? 1 : 0)) return;
  const link = event.target.closest?.('a[data-official-id]');
  if (!link) return;
  const id = Number(link.dataset.officialId);
  track('official_click', id);
}
function stepper(value, decrement, increment, label, row = '') {
  return /* HTML */ `<div class="stepper" role="group" aria-label="${esc(label)}">
    <button
      type="button"
      data-action="${decrement}"
      data-line="${esc(row)}"
      aria-label="减少数量"
      ${value <= 1 ? 'disabled' : ''}
    >
      ${icon('minus')}</button
    ><output aria-label="数量">${value}</output
    ><button
      type="button"
      data-action="${increment}"
      data-line="${esc(row)}"
      aria-label="增加数量"
      ${value >= 99 ? 'disabled' : ''}
    >
      ${icon('plus')}
    </button>
  </div>`;
}
function card(product) {
  const path = esc(shopUrl({ product: product.id }));
  const variants = store.families.get(product.family);
  const feedback = product.deliveryType ? null : window.ShopFeedback?.summary(variants || [product]);
  const title = esc(product.familyName || product.title);
  const imageClass = artworkImage.test(product.image) ? ' card-artwork' :
    ['expansion', 'discovery', 'essentials', 'market'].includes(product.edition) ? ' card-packshot' : '';
  return /* HTML */ `<article class="product merch-card">
    <div class="merch-visual">
      <a class="card-image${imageClass}" href="${path}" data-route aria-label="查看${title}">
        <img src="${esc(product.image)}" alt="${title}" decoding="async" loading="lazy" />
      </a>
      ${variants || product.deliveryType === 'official' ? '' : `<button type="button" class="quick-add" data-action="quick-add" data-id="${product.id}"
        aria-label="将${title}加入购物袋">${icon('plus')}</button>`}
    </div>
    <div class="card-copy">
      <h3><a href="${path}" data-route>${title}</a></h3>
      <div class="merch-buyline"><span class="card-price">${esc(itemPrice(product))}</span>
        ${variants ? `<a class="merch-variants" href="${path}" data-route aria-label="选择${title}的规格">选规格</a>` : ''}
      </div>
      ${feedback ? `<div class="merch-feedback">
        ${feedback.count ? `<span><span aria-hidden="true">★</span><span class="sr-only">评分</span> ${Number(feedback.average).toFixed(1)}</span>` : ''}
        <span>已售 ${amount.format(feedback.sold)} 件</span>
      </div>` : ''}
    </div>
  </article>`;
}
function shopPageTitle(label) {
  return label ? label + ' · 有点东西' : '有点东西';
}

function homePage() {
  const departments = [
    { name: '家居日用', image: 'store-hero-v2', params: { category: '家居日用' } },
    { name: '手机数码', image: 'sound-earbuds', params: { category: '手机数码' } },
    { name: '食品饮料', image: 'roast-beans', params: { category: '食品饮料' } },
  ];
  const editorial = [
    { name: '箱包皮具', image: 'standalone/bags-05', params: { category: '箱包皮具' } },
    { name: '家用电器', image: 'standalone/kitchen-appliances-07', params: { category: '家用电器' } },
    { name: '美妆个护', image: 'standalone/makeup-18', params: { category: '美妆个护' } },
    { name: '文具与文件', image: 'tideline-journal', params: { collection: '文具与文件' } },
  ];
  const picks = (boot?.picks || [31504, 2005, 31024, 32605, 30601, 31207, 3062472113487, 32901])
    .map(id => store.byId.get(id)).filter(Boolean);
  const arrivals = boot ? boot.arrivals.map(id => store.byId.get(id)) : featureByDepartment(
    groupListings(store.catalog.filter(item => item.edition === newestEdition && !picks.some(pick => familyKey(pick) === familyKey(item))))
  ).slice(0, 8);
  return `<div class="home frame">
    <section class="campaigns" aria-label="精选分类">
      ${departments.map(({ name, image, params }, i) => {
        const heading = i === 0 ? 'h1' : 'h2';
        return `<a class="campaign" href="${esc(shopUrl(params, 'catalog'))}" data-route>
          <img src="${shopAssets}images/${image}.webp" alt="" ${i === 0 ? 'fetchpriority="high"' : 'decoding="async"'} />
          <div class="campaign-copy"><${heading}>${name}</${heading}><span class="campaign-go">${icon('arrow')}</span></div>
        </a>`;
      }).join('')}
    </section>
    <section class="home-shelf" aria-labelledby="pick-heading">
      <div class="home-section-head"><h2 id="pick-heading">精选商品</h2><a href="${esc(shopUrl({}, 'catalog'))}" data-route>全部${icon('arrow')}</a></div>
      <div class="grid catalog-grid">${groupListings(picks).map(card).join('')}</div>
    </section>
    <section class="editorial-strip" aria-label="探索频道">
      ${editorial.map(({ name, image, params }) => `<a class="editorial-tile" href="${esc(shopUrl(params, 'catalog'))}" data-route>
        <img src="${shopAssets}images/${image}.webp" alt="" decoding="async" loading="lazy" />
        <div class="tile-foot"><strong>${name}</strong><span class="tile-arrow">${icon('arrow')}</span></div>
      </a>`).join('')}
    </section>
    ${arrivals.length ? `<section class="home-shelf" aria-labelledby="new-heading">
      <div class="home-section-head"><h2 id="new-heading">新品</h2><a href="${esc(shopUrl({ edition: newestEdition }, 'catalog'))}" data-route>全部${icon('arrow')}</a></div>
      <div class="grid catalog-grid">${arrivals.map(card).join('')}</div>
    </section>` : ''}
  </div>`;
}
function navigationGroups() {
  return boot?.navigation || window.COASTFIELD_NAVIGATION || Array.from(store.departments, ([label, collections]) => ({
    label, collections: [...collections], legacy: true,
  }));
}
function activeCategory(params, groups) {
  const collections = params.getAll('collection');
  return groups.find(group => group.label === params.get('category')) ||
    (collections.length ? groups.find(group => collections.every(name => group.collections.includes(name))) : null);
}
function selectNavigationGroup(index) {
  const group = navigationGroups()[index];
  if (!group) return;
  for (const tab of categoryMenu.querySelectorAll('[role="tab"]')) {
    const selected = Number(tab.dataset.group) === index;
    tab.setAttribute('aria-selected', String(selected));
    tab.tabIndex = selected ? 0 : -1;
  }
  const pane = categoryMenu.querySelector('#category-options');
  const params = group.legacy ? { department: group.label } : { category: group.label };
  pane.setAttribute('aria-labelledby', 'category-tab-' + index);
  pane.innerHTML = `<a class="category-featured" data-route href="${esc(shopUrl(params, 'catalog'))}">${esc(group.label)}${icon('arrow')}</a>
    <div class="category-collections">${group.collections.map(name =>
      `<a href="${esc(shopUrl({ collection: name }, 'catalog'))}" data-route>${esc(name)}</a>`).join('')}</div>`;
  pane.scrollTop = 0;
}
function showNavigationGroups() {
  if (store.loading || !categoryNav.open) return;
  const groups = navigationGroups();
  if (!groups.length) return;
  closeSearch();
  categoryMenu.innerHTML = `<div class="category-columns">
    <div class="category-tabs" role="tablist" aria-label="商品大类" aria-orientation="vertical">
      ${groups.map(({ label }, i) => `<button type="button" role="tab" id="category-tab-${i}" aria-controls="category-options" data-group="${i}">${esc(label)}${icon('arrow')}</button>`).join('')}
    </div>
    <div id="category-options" class="category-options" role="tabpanel"></div>
  </div>`;
  const active = activeCategory(readShopRoute().searchParams, groups);
  const index = active ? groups.indexOf(active) : 0;
  selectNavigationGroup(index);
  const selected = categoryMenu.querySelector('[aria-selected="true"]');
  if (selected) selected.parentElement.scrollTop = selected.offsetTop - selected.parentElement.offsetTop;
}
categoryNav.addEventListener('toggle', showNavigationGroups);
categoryMenu.addEventListener('click', event => {
  const tab = event.target.closest('[role="tab"]');
  if (tab) selectNavigationGroup(Number(tab.dataset.group));
});
categoryMenu.addEventListener('pointerover', event => {
  const tab = event.target.closest('[role="tab"]');
  if (event.pointerType === 'mouse' && tab && tab.getAttribute('aria-selected') !== 'true' &&
      !categoryMenu.contains(document.activeElement)) selectNavigationGroup(Number(tab.dataset.group));
});
categoryNav.addEventListener('keydown', event => {
  if (!categoryNav.open) return;
  if (event.key === 'Escape') {
    event.preventDefault();
    categoryNav.open = false;
    categoryNav.querySelector('summary').focus();
    return;
  }
  const tab = event.target.closest('[role="tab"]');
  if (!tab) return;
  const tabs = categoryMenu.querySelectorAll('[role="tab"]');
  const index = Number(tab.dataset.group);
  let next;
  if (event.key === 'ArrowDown') next = (index + 1) % tabs.length;
  if (event.key === 'ArrowUp') next = (index + tabs.length - 1) % tabs.length;
  if (event.key === 'Home') next = 0;
  if (event.key === 'End') next = tabs.length - 1;
  if (next !== undefined) {
    event.preventDefault();
    selectNavigationGroup(next);
    tabs[next].focus();
  } else if (event.key === 'ArrowRight') {
    event.preventDefault();
    categoryMenu.querySelector('.category-featured').focus();
  }
});
document.addEventListener('focusin', event => {
  if (categoryNav.open && !categoryNav.contains(event.target)) categoryNav.open = false;
});
function familyKey(product) {
  return product.family || product.id;
}
function departmentOf(product) {
  return product.department || olderDepartments[product.collection] || product.collection;
}
function searchText(value) {
  return value.normalize('NFKC').toLocaleLowerCase().replace(/(\d)\s+(?=[a-z])/g, '$1');
}
function searchTerms(query) {
  return searchText(query).split(/\s+/).filter(Boolean).map(term => {
    if (!/^\d/.test(term)) return term;
    return new RegExp('(?<![0-9.])' + term.replace(/[.*+?^${}()|[\]\\]/g, '\\$&'));
  });
}
function matches(product, terms) {
  const text = store.search.get(product.id);
  return terms.every(term => typeof term === 'string' ? text.includes(term) : term.test(text));
}
function groupListings(products, sort = '') {
  const groups = new Map();
  for (const product of products) {
    const key = familyKey(product);
    const current = groups.get(key);
    if (!current || (sort === 'low' || sort === 'high' ? comparePrice(product, current, sort) < 0 : product.featured && !current.featured)) {
      groups.set(key, product);
    }
  }
  return [...groups.values()];
}
function comparePrice(a, b, sort) {
  if (a.price == null || b.price == null) return Number(a.price == null) - Number(b.price == null);
  return sort === 'low' ? a.price - b.price : b.price - a.price;
}
function generalShelfOrder(products) {
  if (!products.some(product => product.collection === '水上装备')) return products;
  const regular = [], water = [];
  for (const product of products) {
    (product.collection === '水上装备' ? water : regular).push(product);
  }
  return regular.concat(water);
}
function featureByDepartment(results) {
  const groups = new Map([...store.departments.keys()].map(name => [name, []]));
  for (const product of generalShelfOrder(results)) groups.get(departmentOf(product)).push(product);
  const buckets = [...groups.values()];
  const length = Math.max(0, ...buckets.map(bucket => bucket.length));
  const featured = [];
  for (let row = 0; row < length; row++) {
    for (const bucket of buckets) {
      const result = bucket[row];
      if (result) featured.push(result);
    }
  }
  return featured;
}
function pagination(page, maxPage, params) {
  if (maxPage <= 1) return '';
  const pageUrl = target => esc(shopUrl({ ...params, page: target === 1 ? '' : target }, 'catalog'));
  const visible = Array.from(new Set([1, page - 1, page, page + 1, maxPage]))
    .filter(value => value >= 1 && value <= maxPage).sort((a, b) => a - b);
  const pages = visible.map((value, i) => {
    const gap = i > 0 && value - visible[i - 1] > 1 ? '<span aria-hidden="true">…</span>' : '';
    return `${gap}<a href="${pageUrl(value)}" data-route aria-label="第 ${value} 页"
      ${value === page ? 'aria-current="page"' : ''}>${value}</a>`;
  }).join('');
  return /* HTML */ `<nav class="pagination catalog-pagination" aria-label="商品分页">
    <div class="page-links">
      ${page > 1 ? `<a href="${pageUrl(page - 1)}" data-route rel="prev">上一页</a>` : ''}
      ${pages}
      ${page < maxPage ? `<a href="${pageUrl(page + 1)}" data-route rel="next">下一页</a>` : ''}
    </div>
    ${maxPage > 5 ? `<form class="page-jump" data-page-jump aria-label="跳到指定页">
      <label>跳至<input required aria-label="页码" type="number" min="1" max="${maxPage}" name="page" inputmode="numeric" />页</label>
      <button type="submit">跳转</button>
    </form>` : ''}
  </nav>`;
}
const priceBands = [
  { label: '¥20 以下', min: '', max: '19.99' },
  { label: '¥20–49.99', min: '20', max: '49.99' },
  { label: '¥50–99.99', min: '50', max: '99.99' },
  { label: '¥100–299.99', min: '100', max: '299.99' },
  { label: '¥300 及以上', min: '300', max: '' },
];
const priceBandCeilings = priceBands.map(band => band.max ? Math.round(Number(band.max) * 100) : Infinity);
const ratingFloors = ['4.8', '4.5', '4', '3'];
const shoppingFacets = ['category', 'collection', 'brand'];
const facetKeys = ['department', ...shoppingFacets];
let facetIndex;
let catalogCache;
const optionOrder = new Intl.Collator('zh-CN').compare;

// A landing-page selection can be replaced by the complete browsing catalog.
function currentCatalogCache() {
  if (catalogCache?.source !== store.catalog || catalogCache.length !== store.catalog.length ||
      catalogCache.feedback !== window.ShopFeedback) {
    catalogCache = { source: store.catalog, length: store.catalog.length, feedback: window.ShopFeedback,
      listings: new Map(), facets: new Map(), ratings: new Map() };
  }
  return catalogCache;
}

function cachedResult(cache, key, calculate, limit) {
  let value = cache.get(key);
  if (value === undefined) {
    value = calculate();
    if (cache.size >= limit) cache.delete(cache.keys().next().value);
  } else cache.delete(key);
  cache.set(key, value);
  return value;
}

function listingFeedback(product, cache) {
  if (product.deliveryType) return {count: 0, average: 0, sold: 0};
  const family = familyKey(product);
  if (!cache.has(family)) cache.set(family, window.ShopFeedback?.summary(store.families.get(product.family) || [product]));
  return cache.get(family);
}

function brandLabel(value) {
  const label = String(value || '').normalize('NFKC').trim().replace(/\s+/g, ' ')
    .replace(/^amazon brand\s*[-–—:]\s*/i, '');
  if (/^(?:unknown|n\/?a|none|no brand|generic|不详|未知|无品牌)$/i.test(label)) return '';
  if (/^amazon\s*basics$/i.test(label)) return 'Amazon Basics';
  if (/^amazon\s*commercial$/i.test(label)) return 'AmazonCommercial';
  return label;
}
function getFacetIndex() {
  if (facetIndex?.source === store.catalog && facetIndex.length === store.catalog.length) return facetIndex;
  const brands = new Map();
  const brandNames = new Map();
  const collections = new Map();
  const departments = new Set();
  const byValue = Object.fromEntries(facetKeys.map(key => [key, new Map()]));
  const families = new Map();
  const rows = store.catalog.map(product => {
    const raw = product.brand || product.specs?.['品牌'] || product.specs?.['原始商品品牌'] || '';
    if (!brandNames.has(raw)) {
      const name = brandLabel(raw);
      const key = name.toLocaleLowerCase();
      if (name && !brands.has(key)) brands.set(key, name);
      brandNames.set(raw, brands.get(key) || '');
    }
    const department = departmentOf(product);
    const category = categoryByCollection.get(product.collection) || department;
    departments.add(department);
    if (!collections.has(product.collection)) collections.set(product.collection, new Set());
    collections.get(product.collection).add(department);
    const cents = product.price == null ? null : Math.round(product.price * 100);
    const row = { product, department, category, collection: product.collection, brand: brandNames.get(raw), cents,
      band: cents === null ? null : String(priceBandCeilings.findIndex(ceiling => cents <= ceiling)) };
    for (const key of facetKeys) {
      const buckets = byValue[key];
      if (!buckets.has(row[key])) buckets.set(row[key], []);
      buckets.get(row[key]).push(row);
    }
    const family = familyKey(product);
    if (!families.has(family)) families.set(family, []);
    families.get(family).push(row);
    return row;
  });
  facetIndex = { source: store.catalog, length: store.catalog.length, rows, families, byValue, brands, collections, departments };
  return facetIndex;
}
function moneyParam(raw) {
  if (raw == null || raw === '') return '';
  const value = String(raw).trim();
  if (!/^(?:\d+(?:\.\d{0,2})?|\.\d{1,2})$/.test(value) || !Number.isSafeInteger(Math.round(Number(value) * 100))) return '';
  return String(Number(value));
}
function catalogFilters(params) {
  const options = name => [...new Set(params.getAll(name).map(s => s.trim()).filter(Boolean))];
  const edition = params.get('edition');
  const requestedRating = Number(params.get('rating'));
  const sort = params.get('sort');
  return {
    department: options('department'), category: options('category'), collection: options('collection'),
    brand: [...new Set(options('brand').map(b => getFacetIndex().brands.get(brandLabel(b).toLocaleLowerCase()) || b))],
    min: moneyParam(params.get('min')), max: moneyParam(params.get('max')),
    rating: window.ShopFeedback && requestedRating > 0 && requestedRating <= 5 ? String(requestedRating) : '',
    edition: ['standalone', 'expansion', 'discovery', 'essentials', newestEdition].includes(edition) ? edition : '',
    q: (params.get('q') || '').trim().slice(0, 80),
    sort: ['low', 'high'].includes(sort) || (window.ShopFeedback && ['sold', 'rated'].includes(sort)) ? sort : '',
  };
}
function matchingFilters(filters) {
  return {
    ...filters, terms: searchTerms(filters.q), department: new Set(filters.department), category: new Set(filters.category),
    collection: new Set(filters.collection), brand: new Set(filters.brand), rating: Number(filters.rating),
    priced: filters.min !== '' || filters.max !== '',
    min: filters.min === '' ? 0 : Math.round(Number(filters.min) * 100),
    max: filters.max === '' ? Infinity : Math.round(Number(filters.max) * 100),
  };
}

function facetCounts(filters, ratings) {
  const index = getFacetIndex();
  const match = matchingFilters(filters);
  const floors = filters.rating && !ratingFloors.includes(filters.rating) ? [...ratingFloors, filters.rating] : ratingFloors;
  const facets = Object.fromEntries([...facetKeys, 'price', 'rating', 'edition'].map(key => [key, new Map()]));
  let count = 0;
  // Process each family together: a style with three matching sizes contributes one count to that option.
  function add(key, value, family) {
    if (!value) return;
    const counts = facets[key];
    const entry = counts.get(value);
    if (!entry) counts.set(value, { size: 1, last: family });
    else if (entry.last !== family) {
      entry.last = family;
      entry.size++;
    }
  }
  for (const [family, rows] of index.families) {
    let matched = false;
    let rating;
    for (const row of rows) {
      if (match.terms.length && !matches(row.product, match.terms)) continue;
      const department = !match.department.size || match.department.has(row.department);
      const category = !match.category.size || match.category.has(row.category);
      const collection = !match.collection.size || match.collection.has(row.collection);
      const brand = !match.brand.size || match.brand.has(row.brand);
      const edition = !match.edition || match.edition === row.product.edition;
      const price = row.cents === null ? !match.priced : row.cents >= match.min && row.cents <= match.max;
      rating ??= listingFeedback(row.product, ratings);
      const score = !match.rating || (rating?.count && rating.average >= match.rating);
      const channel = department && category && collection;
      if (brand && edition && score && price) {
        // Switching departments also clears subcategories outside the newly selected department.
        if (category) add('department', row.department, family);
        add('category', row.category, family);
        if (department && category) add('collection', row.collection, family);
        if (channel) matched = true;
      }
      if (!channel) continue;
      if (edition && score && price) add('brand', row.brand, family);
      if (brand && score && price) add('edition', row.product.edition, family);
      if (brand && edition && score) add('price', row.band, family);
      if (brand && edition && price && rating?.count) {
        for (const floor of floors) if (rating.average >= Number(floor)) add('rating', floor, family);
      }
    }
    if (matched) count++;
  }
  return { count, facets };
}

function matchingListings(filters, ratings) {
  const unfiltered = !filters.q && facetKeys.every(key => !filters[key].length) &&
    !filters.rating && !filters.edition && filters.min === '' && filters.max === '';
  let items;
  if (unfiltered) {
    items = ['low', 'high'].includes(filters.sort) ? groupListings(store.catalog, filters.sort) : [...store.listings];
  } else {
    const index = getFacetIndex();
    const match = matchingFilters(filters);
    let candidates = index.rows;
    // A single facet bucket retains original SKU order, including tie-breaks across matching families.
    for (const key of facetKeys) {
      if (filters[key].length !== 1) continue;
      const subset = index.byValue[key].get(filters[key][0]) || [];
      if (subset.length < candidates.length) candidates = subset;
    }
    const matched = [];
    for (const row of candidates) {
      if ((match.department.size && !match.department.has(row.department)) ||
          (match.category.size && !match.category.has(row.category)) ||
          (match.collection.size && !match.collection.has(row.collection)) || (match.brand.size && !match.brand.has(row.brand)) ||
          (match.priced && (row.cents === null || row.cents < match.min || row.cents > match.max)) || (match.edition && row.product.edition !== match.edition) ||
          (match.terms.length && !matches(row.product, match.terms))) continue;
      if (match.rating) {
        const rating = listingFeedback(row.product, ratings);
        if (!rating?.count || rating.average < match.rating) continue;
      }
      matched.push(row.product);
    }
    items = groupListings(matched, filters.sort);
  }
  if (filters.sort === 'low' || filters.sort === 'high') items.sort((a, b) => comparePrice(a, b, filters.sort));
  else if (filters.sort === 'sold' || filters.sort === 'rated') {
    const ranked = items.map(product => ({ product, feedback: listingFeedback(product, ratings) }));
    ranked.sort((a, b) => filters.sort === 'sold' ? b.feedback.sold - a.feedback.sold :
      b.feedback.average - a.feedback.average || b.feedback.count - a.feedback.count);
    items = ranked.map(row => row.product);
  } else if (!filters.q) {
    items = filters.department.length || filters.category.length || filters.collection.length
      ? generalShelfOrder(items) : featureByDepartment(items);
  }
  return items;
}

function catalogResults(filters, wantFacets = false) {
  const cache = currentCatalogCache();
  const key = JSON.stringify(wantFacets ? { ...filters, sort: '' } : filters);
  if (wantFacets) return cachedResult(cache.facets, key, () => facetCounts(filters, cache.ratings), 4);
  return cachedResult(cache.listings, key, () => matchingListings(filters, cache.ratings), 16);
}
function filterChips(state) {
  const chips = [];
  function add(label, changes) {
    chips.push(`<a data-route class="filter-chip" aria-label="移除${esc(label)}" href="${esc(shopUrl({...state, ...changes}, 'catalog'))}">${esc(label)} ${icon('close')}</a>`);
  }
  if (state.q) add('“' + state.q + '”', { q: '' });
  for (const key of facetKeys) for (const value of state[key]) {
    const remaining = state[key].filter(x => x !== value);
    const changes = { [key]: remaining };
    if (key === 'department' && remaining.length) {
      changes.collection = state.collection.filter(shelf => remaining.some(dep => getFacetIndex().collections.get(shelf)?.has(dep)));
    }
    if (key === 'category' && remaining.length) {
      changes.collection = state.collection.filter(shelf => remaining.includes(categoryByCollection.get(shelf)));
    }
    add(value, changes);
  }
  if (state.edition) add(state.edition === newestEdition ? '新品' : '往期上新', { edition: '' });
  if (state.min !== '' || state.max !== '') {
    const label = state.min && state.max ? price(state.min) + '–' + price(state.max) :
      state.min ? price(state.min) + ' 起' : price(state.max) + ' 以内';
    add(label, { min: '', max: '' });
  }
  if (state.rating) add(state.rating + ' 星及以上', { rating: '' });
  return chips;
}
function catalogPage(params, preview) {
  const state = catalogFilters(params);
  const items = preview ? preview.first.map(id => store.byId.get(id)) : catalogResults(state);
  const total = preview ? preview.total : items.length;
  const maxPage = Math.max(1, Math.ceil(total / pageSize));
  const page = Math.max(1, Math.min(maxPage, Number.parseInt(params.get('page'), 10) || 1));
  const listings = items.slice((page - 1) * pageSize, page * pageSize);
  const chips = filterChips(state);
  const title = state.q ? '搜索结果' : state.collection.join('、') || state.category.join('、') || state.department.join('、') ||
    (state.edition === newestEdition ? '新品' : state.edition ? '往期上新' : '全部商品');
  const showAll = esc(shopUrl({ sort: state.sort }, 'catalog'));
  const membership = state.category.length === 1 && state.category[0] === '品牌会员' &&
    navigationGroups().find(group => group.label === '品牌会员');
  const memberTypes = membership ? ['', ...membership.collections].map(name => {
    const selected = name ? state.collection.length === 1 && state.collection[0] === name : !state.collection.length;
    const href = shopUrl({...state, collection: name ? [name] : []}, 'catalog');
    return `<a data-route href="${esc(href)}"${selected ? ' aria-current="page"' : ''}>${esc(name || '全部会员')}</a>`;
  }).join('') : '';
  const shortcut = (key, text) => `<button class="facet-shortcut" type="button" data-action="filters" data-section="${key}" aria-haspopup="dialog">${text}${icon('chev')}</button>`;
  return `<section class="catalog frame collection-page" id="catalog" aria-labelledby="catalog-title">
    <div class="collection-head">
      <h1 id="catalog-title">${esc(title)}</h1>
      <span class="collection-count">${amount.format(total)}</span>
    </div>
    ${memberTypes ? `<nav class="member-types" aria-label="会员类型">${memberTypes}</nav>` : ''}
    <div class="collection-toolbar">
      <div class="collection-actions"><button type="button" class="filter-trigger" data-action="filters" aria-haspopup="dialog">
        <svg aria-hidden="true" viewBox="0 0 24 24"><path d="M3 7h9m4 0h5M3 17h3m4 0h11"/><circle cx="14" cy="7" r="2"/><circle cx="8" cy="17" r="2"/></svg>
        筛选${chips.length ? `<span>${chips.length}</span>` : ''}</button>
        ${shortcut('brand','品牌')}${shortcut('price','价格')}${window.ShopFeedback ? shortcut('rating','评分') : ''}
      </div>
      <label class="collection-sort"><span class="sr-only">商品排序</span><select id="sort">
        ${[['','精选排序'], ...(window.ShopFeedback ? [['sold','销量优先'],['rated','评分优先']] : []), ['low','价格从低到高'], ['high','价格从高到低']].map(([value, label]) =>
          `<option value="${value}" ${state.sort === value ? 'selected' : ''}>${label}</option>`).join('')}</select>${icon('chev')}</label>
    </div>
    ${chips.length ? `<nav class="collection-selected" aria-label="已选筛选条件">${chips.join('')}<a class="clear-filters" data-route href="${showAll}">清空</a></nav>` : ''}
    ${listings.length ? `<div class="grid catalog-grid">${listings.map(card).join('')}</div>` :
      `<div class="empty collection-empty"><h2>没有找到商品</h2><button class="button line" type="button" data-action="filters">调整筛选</button></div>`}
    ${pagination(page, maxPage, state)}
    <dialog id="facet-dialog" aria-labelledby="facet-title"></dialog>
  </section>`;
}
function openFilters(sectionName) {
  if (!browseReady) {
    const route = location.href;
    ensureBrowse().then(() => { if (location.href === route) openFilters(sectionName); })
      .catch(() => notice('筛选暂时无法加载，请重试'));
    return;
  }
  const dialog = main.querySelector('#facet-dialog');
  if (!dialog) return;
  const initial = catalogFilters(readShopRoute().searchParams);
  const index = getFacetIndex();
  let inventory = catalogResults(initial, true);
  const field = (key, label, content) => `<details class="facet-set" data-set="${key}" ${key === (sectionName || 'category') ? 'open' : ''}>
    <summary>${label}${icon('chev')}</summary><div class="facet-content">${content}</div></details>`;
  const deferredChoices = new Map();
  function checkRow(key, value) {
    return `<label data-option="${key}"><input type="checkbox" name="${key}" value="${esc(value)}"
      ${initial[key].includes(value) ? 'checked' : ''}><span>${esc(value)}</span><small></small></label>`;
  }
  function checks(key, label, source) {
    const options = [...new Set([...initial[key], ...source])];
    options.sort((a, b) => Number(initial[key].includes(b)) - Number(initial[key].includes(a)) ||
      (inventory.facets[key].get(b)?.size || 0) - (inventory.facets[key].get(a)?.size || 0) || optionOrder(a, b));
    const search = options.length > 18 ? `<input class="facet-search" type="search" data-find="${key}" placeholder="查找${label}" aria-label="查找${label}">` : '';
    // Keep applied choices in the form even while their section is closed.
    const visibleOptions = key === (sectionName || 'category') ? options : initial[key];
    if (visibleOptions !== options) deferredChoices.set(key, options.filter(value => !initial[key].includes(value)));
    return field(key, label, search + `<div class="facet-checks">${visibleOptions.map(value => checkRow(key, value)).join('')}</div>
      <p class="facet-none" hidden>没有匹配选项</p>`);
  }
  const rates = [...new Set([...ratingFloors, initial.rating].filter(Boolean))].sort((a,b) => b-a);
  const editions = [...new Set([newestEdition, initial.edition].filter(Boolean))];
  dialog.innerHTML = `<form method="get" class="facet-form">
    <header class="facet-head"><h2 id="facet-title">筛选</h2><button type="button" data-facet-close aria-label="关闭筛选">${icon('close')}</button></header>
    <div class="facet-body">
      ${checks('category', '商品分类', index.byValue.category.keys())}
      ${checks('collection', '细分类', index.collections.keys())}
      ${checks('brand', '品牌', index.brands.values())}
      ${field('price', '价格', `<div class="price-bands">${priceBands.map((band,i) =>
        `<button type="button" data-band="${i}">${band.label}</button>`).join('')}</div>
        <div class="custom-price"><label>最低价 <span>¥ <input name="min" type="number" min="0" step="0.01" inputmode="decimal" value="${esc(initial.min)}" placeholder="不限"></span></label>
        <i aria-hidden="true">–</i><label>最高价 <span>¥ <input name="max" type="number" min="0" step="0.01" inputmode="decimal" value="${esc(initial.max)}" placeholder="不限"></span></label></div>
        <p class="facet-error" id="facet-price-error" role="status"></p>`)}
      ${window.ShopFeedback ? field('rating', '评分', `<div class="facet-ratings">
        <label><input type="radio" name="rating" value="" ${!initial.rating ? 'checked' : ''}><span>不限评分</span></label>
        ${rates.map(value => `<label data-option="rating"><input type="radio" name="rating" value="${esc(value)}" ${initial.rating === value ? 'checked' : ''}>
          <span>${esc(value)} 星及以上</span><small></small></label>`).join('')}</div>`) : ''}
      ${field('edition', '上新', `<div class="facet-ratings"><label><input type="radio" name="edition" value="" ${!initial.edition ? 'checked' : ''}><span>不限上新时间</span></label>
        ${editions.map(value => `<label data-option="edition"><input type="radio" name="edition" value="${esc(value)}" ${initial.edition === value ? 'checked' : ''}>
        <span>${value === newestEdition ? '本次上新' : '往期上新'}</span><small></small></label>`).join('')}</div>`)}
    </div>
    <footer class="facet-foot"><span class="sr-only" data-facet-count role="status"></span><button type="button" data-facet-reset>重置</button><button class="button dark" type="submit">应用筛选</button></footer>
  </form>`;
  const form = dialog.querySelector('form');
  const readRows = container => [...container.querySelectorAll('[data-option]')].map(label => ({ label, key: label.dataset.option,
    input: label.querySelector('input'), counter: label.querySelector('small') }));
  const rows = readRows(form);
  const searches = new Map([...form.querySelectorAll('[data-find]')].map(input => [input.dataset.find, input]));
  const groupByName = new Map([...form.querySelectorAll('[data-set]')].map(group => [group.dataset.set, group]));
  for (const [key, group] of groupByName) {
    if (!deferredChoices.has(key)) continue;
    group.addEventListener('toggle', () => {
      if (!group.open || !deferredChoices.has(key)) return;
      const template = document.createElement('template');
      template.innerHTML = deferredChoices.get(key).map(value => checkRow(key, value)).join('');
      deferredChoices.delete(key);
      rows.push(...readRows(template.content));
      group.querySelector('.facet-checks').append(template.content);
      paintOptions();
    });
  }
  let legacyDepartments = initial.department;
  function draft() {
    const data = new FormData(form);
    return { ...initial, department: legacyDepartments, ...Object.fromEntries(shoppingFacets.map(key => [key, data.getAll(key)])),
      edition: data.get('edition') || '', rating: data.get('rating') || '', min: moneyParam(data.get('min')), max: moneyParam(data.get('max')) };
  }
  function validPrices() {
    const min = form.elements.min, max = form.elements.max;
    const invalid = [min,max].find(input => input.validity.badInput || input.value !== '' && moneyParam(input.value) === '');
    const reversed = !invalid && min.value !== '' && max.value !== '' && Number(min.value) > Number(max.value);
    const error = invalid ? '请输入大于或等于零的金额，最多两位小数。' : reversed ? '最高价不能低于最低价。' : '';
    const problem = invalid || (reversed ? max : null);
    for (const input of [min,max]) {
      input.setCustomValidity(input === problem ? error : '');
      input.setAttribute('aria-invalid', String(input === problem));
      input.setAttribute('aria-describedby','facet-price-error');
    }
    form.querySelector('.facet-error').textContent = error;
    return !error;
  }
  function paintOptions() {
    const visible = new Set();
    const terms = new Map([...searches].map(([key,input]) => [key,searchText(input.value.trim())]));
    for (const {label,key,input,counter} of rows) {
      const count = inventory.facets[key].get(input.value)?.size || 0;
      const term = terms.get(key);
      label.hidden = (!count && !input.checked) || Boolean(term && !searchText(input.value).includes(term));
      if (!label.hidden) visible.add(key);
      counter.textContent = amount.format(count);
    }
    for (const key of shoppingFacets) groupByName.get(key).querySelector('.facet-none').hidden = visible.has(key);
  }
  function update(useExisting = false) {
    const state = draft();
    const valid = validPrices();
    const submit = form.querySelector('[type="submit"]');
    submit.disabled = !valid;
    if (valid && !useExisting) inventory = catalogResults(state, true);
    form.querySelector('[data-facet-count]').textContent = valid ? `匹配 ${amount.format(inventory.count)} 款商品` : '';
    for (const btn of form.querySelectorAll('[data-band]')) {
      const band = priceBands[Number(btn.dataset.band)];
      const active = state.min === band.min && state.max === band.max;
      btn.setAttribute('aria-pressed', String(active));
      btn.disabled = !active && !inventory.facets.price.has(btn.dataset.band);
    }
    paintOptions();
  }
  form.addEventListener('change', event => {
    if (event.target.name === 'category') {
      legacyDepartments = [];
      const selected = new FormData(form).getAll('category');
      for (const input of form.querySelectorAll('[name="collection"]:checked')) {
        if (selected.length && !selected.includes(categoryByCollection.get(input.value))) input.checked = false;
      }
    }
    if (!['min','max'].includes(event.target.name) && !event.target.matches('[data-find]')) update();
  });
  form.addEventListener('input', event => {
    if (event.target.matches('[data-find]')) paintOptions();
    if (['min','max'].includes(event.target.name)) update();
  });
  form.addEventListener('click', event => {
    const button = event.target.closest('button');
    if (!button) return;
    if (button.hasAttribute('data-facet-close')) dialog.close();
    else if (button.hasAttribute('data-facet-reset')) {
      legacyDepartments = [];
      for (const input of form.querySelectorAll('input')) {
        if (input.type === 'checkbox' || input.type === 'radio') input.checked = input.type === 'radio' && input.value === '';
        else input.value = '';
      }
      update();
    } else if (button.hasAttribute('data-band')) {
      const band = priceBands[Number(button.dataset.band)];
      const clear = button.getAttribute('aria-pressed') === 'true';
      form.elements.min.value = clear ? '' : band.min;
      form.elements.max.value = clear ? '' : band.max;
      update();
    }
  });
  form.addEventListener('submit', event => {
    event.preventDefault();
    if (!validPrices()) return;
    const path = shopUrl(draft(), 'catalog');
    dialog.close();
    navigate(path);
    main.querySelector('.filter-trigger')?.focus({ preventScroll: true });
  });
  dialog.onclick = event => {
    if (event.target === dialog) {
      const rect = dialog.getBoundingClientRect();
      if (event.clientX < rect.left || event.clientX > rect.right || event.clientY < rect.top || event.clientY > rect.bottom) dialog.close();
    }
  };
  update(true);
  dialog.showModal();
  const target = groupByName.get(sectionName);
  if (target) {
    target.querySelector('summary').focus({preventScroll:true});
    target.scrollIntoView({block:'nearest'});
  }
}
function productGallery(product) {
  const externalPhotos = ['expansion', 'discovery', 'essentials', 'market'].includes(product.edition);
  const artwork = artworkImage.test(product.image);
  const photos = [
    { image: product.image, alt: product.title, label: '商品图' },
    ...(product.gallery || []).map(photo => ({ ...photo, label: photo.label || '使用场景' })),
  ];
  const choices = photos
    .map(
      (photo, i) =>
        /* HTML */ ` <button
          type="button"
          class="photo-choice"
          data-action="photo"
          data-image="${esc(photo.image)}"
          data-alt="${esc(photo.alt)}"
          aria-label="查看${esc(photo.label)}：${esc(photo.alt)}"
          aria-controls="product-photo"
          aria-pressed="${i === 0}"
        >
          <img src="${esc(photo.image)}" alt="" decoding="async" />
        </button>`,
    )
    .join('');
  return /* HTML */ `<div class="gallery-group${externalPhotos && !artwork ? ' expanded-gallery' : ''}${photos.length > 1 ? ' has-photos' : ''}">
    <figure class="gallery">
      <img
        id="product-photo"
        src="${esc(photos[0].image)}"
        alt="${esc(photos[0].alt)}"
        fetchpriority="high"
      />
    </figure>
    ${photos.length > 1
      ? /* HTML */ `<div class="photo-choices" role="group" aria-label="切换商品图片">${choices}</div>`
      : ''}
  </div>`;
}
const reviewsPerPage = 4;

function reviewSelection(group, summary, change = {}) {
  const family = familyKey(group[0]);
  const rating = change.stars ?? readShopRoute().searchParams.get('rating');
  const stars = /^[1-5]$/.test(rating) ? Number(rating) : 0;
  const count = stars ? summary.stars[stars - 1] : summary.count;
  const pages = Math.max(1, Math.ceil(count / reviewsPerPage));
  const saved = history.state?.shopReviews;
  const requestedPage = change.page ?? (saved?.family === family && saved.stars === stars ? saved.page : 1);
  const page = Number.isInteger(requestedPage) ? Math.max(1, Math.min(pages, requestedPage)) : 1;
  return { family, stars, count, page, pages };
}

function reviewResults(group, selection) {
  const { stars, count, page, pages } = selection;
  const reviews = window.ShopFeedback.reviews(group, { stars, offset: (page - 1) * reviewsPerPage, limit: reviewsPerPage });
  const heading = stars ? `${stars} 星评价` : '全部评价';
  return `<h3 id="review-list-title" class="${stars ? 'review-filter-title' : 'sr-only'}" tabindex="-1">${heading}<small>${amount.format(count)} 条</small></h3>
    ${reviews.length ? `<ul class="customer-reviews" aria-labelledby="review-list-title">${reviews.map(review => `<li>
      <div class="review-byline"><strong>${esc(review.author)}</strong>
        <span class="customer-stars" role="img" aria-label="${review.stars} 星">${'★'.repeat(review.stars)}<span>${'☆'.repeat(5 - review.stars)}</span></span>
        <time datetime="${esc(review.date)}">${esc(review.date)}</time>
      </div>
      <p>${esc(review.text)}</p>
      ${review.variant ? `<small class="review-variant">规格 · ${esc(review.variant)}</small>` : ''}
    </li>`).join('')}</ul>` : '<p class="reviews-empty">暂无该星级的评价</p>'}
    ${pages > 1 ? `<nav class="reviews-pagination" aria-label="评价分页">
      <button type="button" data-action="review-page" data-page="${page - 1}" ${page === 1 ? 'disabled' : ''}>上一页</button>
      <label><select id="reviews-page" aria-label="选择评价页码">${Array.from({ length: pages }, (_, i) =>
        `<option value="${i + 1}" ${page === i + 1 ? 'selected' : ''}>第 ${i + 1} 页</option>`).join('')}</select><span> / ${pages} 页</span></label>
      <button type="button" data-action="review-page" data-page="${page + 1}" ${page === pages ? 'disabled' : ''}>下一页</button>
    </nav>` : ''}`;
}

function productReviews(group, summary) {
  const selection = reviewSelection(group, summary);
  return `<section class="product-feedback" data-product="${group[0].id}" aria-labelledby="reviews-heading">
    <h2 id="reviews-heading" tabindex="-1">商品评价 <small>${amount.format(summary.count)} 条</small></h2>
    <div class="feedback-layout">
      <div class="feedback-overview">
        <div class="feedback-score"><strong>${summary.count ? summary.average.toFixed(1) : '—'}</strong><span>/ 5</span></div>
        <div class="rating-filters" role="group" aria-label="按星级筛选评价">
          ${[5, 4, 3, 2, 1].map(stars => {
            const count = summary.stars[stars - 1];
            const share = summary.count ? count / summary.count * 100 : 0;
            return `<button type="button" data-action="review-filter" data-stars="${stars}" aria-pressed="${selection.stars === stars}"
                aria-label="${stars} 星，${count} 条评价" aria-controls="review-results">
              <span>${stars} 星</span><span class="rating-track" aria-hidden="true"><i style="width:${share}%"></i></span><span>${amount.format(count)}</span>
            </button>`;
          }).join('')}
          <button type="button" class="all-ratings" data-action="review-filter" data-stars="0"
            aria-pressed="${selection.stars === 0}" aria-controls="review-results">全部星级</button>
        </div>
      </div>
      <div id="review-results">${reviewResults(group, selection)}</div>
    </div>
    <p id="reviews-status" class="sr-only" role="status"></p>
  </section>`;
}

function changeReviews(control, stars, page) {
  const section = control.closest('.product-feedback');
  const product = store.byId.get(Number(section.dataset.product));
  const group = store.families.get(product.family) || [product];
  const summary = window.ShopFeedback.summary(group);
  const selection = reviewSelection(group, summary, { stars, page });
  const url = readShopRoute();
  if (selection.stars) url.searchParams.set('rating', selection.stars);
  else url.searchParams.delete('rating');
  url.hash = 'reviews-heading';
  history.replaceState({ ...history.state, shopReviews: { family: selection.family, stars: selection.stars, page: selection.page } }, '', routePath(url));
  section.querySelector('#review-results').innerHTML = reviewResults(group, selection);
  if (stars != null) {
    for (const filter of section.querySelectorAll('[data-stars]'))
      filter.setAttribute('aria-pressed', String(Number(filter.dataset.stars) === selection.stars));
    section.querySelector('#reviews-status').textContent = `${selection.stars ? selection.stars + ' 星' : '全部星级'}，${selection.count} 条评价`;
  } else {
    const heading = section.querySelector('#review-list-title');
    heading.focus({ preventScroll: true });
    heading.scrollIntoView({ block: 'nearest' });
  }
}

const detailSpecLabels = {
  '登记尺寸': '尺寸', '物品重量': '重量', '原始商品品牌': '品牌',
  '原厂货号': '厂商货号', '原厂型号': '型号', '商品编号': '商品货号'
};
const archiveSpecLabels = new Set(['馆藏编号', '馆藏机构', '原文编目主题', '底本来源']);

function productSpecRows(product) {
  const rows = new Map();
  for (const [label, raw] of Object.entries(product.specs || {})) {
    if (archiveSpecLabels.has(label)) continue;
    const key = detailSpecLabels[label] || label;
    const value = key === '品牌' ? brandLabel(raw) : String(raw ?? '').trim();
    if (value) rows.set(key, value);
  }
  if (product.model && !/^CFX-/i.test(product.model) &&
      !rows.has('型号') && ![...rows.values()].includes(product.model)) rows.set('型号', product.model);
  if (rows.has('作者') && product.nameEn && product.nameEn !== product.title) rows.set('原书名', product.nameEn);
  const pack = (product.nameEn || '').match(/\((\d+)\s*[- ]?pack\)\s*$/i);
  if (pack && !rows.has('包装') && !rows.has('包装数量')) rows.set('包装数量', `${Number(pack[1])} 件装`);
  if (product.includes && ![product.title, product.familyName, rows.get('商品类型'), ...rows.values()].includes(product.includes)) {
    rows.set(product.deliveryType ? '服务内容' : '包装清单', product.includes);
  }
  return [...rows];
}

function productIntroduction(product, specRows) {
  const key = value => (value || '').replace(/[\p{P}\s]/gu, '').toLowerCase();
  const tidy = value => (value || '').trim().replace(/登记尺寸/g, '尺寸')
    .replace(/馆藏图像/g, '原作').replace(/馆藏照片/g, '原作照片');
  const specs = product.specs || {};
  let description = tidy(product.description);
  let story = tidy(product.story);
  if (specs['原作题名']) {
    // The artwork story repeats archival attribution followed by the first product feature.
    story = '';
  }
  if (specs['作者']) {
    description = description.replace(/主题包括[^。]*。?$/, '');
    if (key(product.nameEn).startsWith(key(story))) story = '';
  }
  const descriptionKey = key(description);
  const fullTitleKey = key(product.nameEn);
  if (descriptionKey.includes(key(story)) || key(story) === fullTitleKey) {
    story = '';
  } else if (descriptionKey && key(story).startsWith(descriptionKey)) {
    const letters = [...story.matchAll(/[^\p{P}\s]/gu)];
    const last = letters[Array.from(descriptionKey).length - 1];
    if (last) story = story.slice(last.index + last[0].length).replace(/^[\p{P}\s]+/u, '');
  }
  const shown = [descriptionKey, key(story)];
  const facts = new Set(Object.entries(specs).flatMap(([label, value]) =>
    [key(String(value)), key(tidy(label) + value)]));
  const features = (product.features || []).map(tidy).filter(value => {
    const text = key(value);
    if (!text || shown.some(line => line.includes(text)) || facts.has(text) ||
        (fullTitleKey && text === key('英文书名') + fullTitleKey)) return false;
    shown.push(text);
    return true;
  });
  const packSize = specRows.find(([label]) => label === '包装数量')?.[1];
  if (packSize && !description.includes(packSize)) description = description.replace(/，尺寸约 /, `，${packSize}，尺寸约 `);
  if (!description && !story && !features.length) return '';
  return `<details open class="product-introduction">
    <summary>商品介绍 ${icon('chev')}</summary>
    <div class="disclosure-copy">${[description, story].filter(Boolean).map(value => `<p>${esc(value)}</p>`).join('')}
      ${features.length ? `<ul>${features.map(value => `<li>${esc(value)}</li>`).join('')}</ul>` : ''}
    </div>
  </details>`;
}

let relatedIndex;
function relatedListings(product) {
  const listings = store.listings;
  if (relatedIndex?.source !== listings || relatedIndex.length !== listings.length) {
    const byCollection = new Map(), byDepartment = new Map();
    for (const item of listings) {
      const department = departmentOf(item);
      if (!byCollection.has(item.collection)) byCollection.set(item.collection, []);
      if (!byDepartment.has(department)) byDepartment.set(department, []);
      byCollection.get(item.collection).push(item);
      byDepartment.get(department).push(item);
    }
    relatedIndex = {source: listings, length: listings.length, byCollection, byDepartment};
  }
  const family = familyKey(product), department = departmentOf(product);
  const related = [];
  function fill(candidates, accept) {
    for (const item of candidates || []) {
      if (familyKey(item) !== family && accept(item)) related.push(item);
      if (related.length === 4) break;
    }
  }
  fill(relatedIndex.byCollection.get(product.collection), () => true);
  if (related.length < 4) fill(relatedIndex.byDepartment.get(department), item => item.collection !== product.collection);
  if (related.length < 4) fill(listings, item => item.collection !== product.collection && departmentOf(item) !== department);
  return related;
}

function detailPage(product) {
  const variants = store.families.get(product.family);
  const group = variants || [product];
  const digital = product.deliveryType === 'digital';
  const official = product.deliveryType === 'official';
  const membership = official && product.official?.priceFen && Number.isFinite(product.price);
  const partner = membership ? '' : officialUrl(product);
  const entitled = product.service?.kind === 'resource' ?
    serviceAccess()?.available.find(item => item.key === product.service.key) : null;
  const feedback = digital || official ? null : window.ShopFeedback?.summary(group);
  const familyTitle = product.familyName || product.title;
  const color = ['图片所示', '见商品图'].includes(product.color) ? '' : product.color;
  const titleParts = familyTitle.split(' · ');
  const title = !product.familyName && product.edition === 'expansion' && titleParts.length === 2 &&
    product.nameEn?.startsWith(titleParts[1]) ? titleParts[0] : familyTitle;
  const specRows = productSpecRows(product);
  const specs = specRows
    .map(([label, value]) => `<div><dt>${esc(label)}</dt><dd>${esc(value)}</dd></div>`).join('');
  const brand = brandLabel(product.brand) || specRows.find(([label]) => label === '品牌')?.[1];
  const facts = specRows.filter(([label, value]) =>
    /尺寸|重量|净重|净含量|材质|材料|容量|分辨率|视频上限|续航|电池|视角|功率|包装数量|装帧|语种|作者|装裱|适配|兼容|有效期|文件格式|交付方式/.test(label) &&
    String(value).length <= 55 && value !== product.option && value !== color
  ).slice(0, 3);
  let options = '';
  if (variants?.length > 4) {
    options = `<label class="option-row" for="product-variant"><span>选择规格</span>
      <select id="product-variant">${variants.map(item =>
        `<option value="${item.id}" ${item.id === product.id ? 'selected' : ''}>${esc(item.option)} · ${price(item.price)}</option>`
      ).join('')}</select></label>`;
  } else if (variants?.length > 1) {
    const url = readShopRoute();
    options = `<div class="option-row" role="group" aria-label="选择规格"><span>选择规格</span>
      <div class="variant-choices">${variants.map(item => {
        url.searchParams.set('product', item.id);
        return `<a data-route data-variant="${item.id}" href="${esc(routePath(url))}" ${item.id === product.id ? 'aria-current="true"' : ''}>${esc(item.option)}</a>`;
      }).join('')}</div></div>`;
  }
  const related = relatedListings(product);
  return /* HTML */ `<div class="frame detail-page">
    <a class="collection-back" data-route href="${esc(shopUrl({collection: product.collection}, 'catalog'))}">
      ${icon('chev')}${esc(product.collection)}
    </a>
    <section class="product-layout" aria-labelledby="product-title">
      ${productGallery(product)}
      <div class="product-summary">
        ${brand ? `<p class="product-brand">${esc(brand)}</p>` : ''}
        <h1 id="product-title">${esc(title)}</h1>
        ${feedback ? `<div class="product-feedback-line">
          <button type="button" data-action="show-reviews" aria-controls="reviews-heading"
            aria-label="${feedback.count ? `评分 ${feedback.average.toFixed(1)} 分，` : ''}查看 ${amount.format(feedback.count)} 条评价">
            ${feedback.count ? `<span class="summary-star" aria-hidden="true">★</span><strong>${feedback.average.toFixed(1)}</strong>` : ''}<span>${amount.format(feedback.count)} 条评价</span>
          </button><span>已售 ${amount.format(feedback.sold)} 件</span>
        </div>` : ''}
        <p class="price${official && !membership ? ' official-price' : ''}" aria-label="${esc(itemPrice(product))}">${official && !membership ? esc(itemPrice(product)) : `<small>¥</small>${amount.format(product.price)}${membership ? '<small> / 月</small>' : ''}`}</p>
        ${membership ? `<p class="member-reference">官方参考价 ${price(product.official.priceFen / 100)} / 月 <span>6 折</span></p>` : ''}
        ${facts.length ? `<dl class="product-facts">${facts.map(([label, value]) =>
          `<div><dt>${esc(label)}</dt><dd>${esc(value)}</dd></div>`).join('')}</dl>` : ''}
        ${official ? '' : `<div class="purchase-options">
          ${color ? `<div class="option-row"><span>配色</span><strong>${esc(color)}</strong></div>` : ''}
          ${options}
          ${product.service?.kind === 'resource' ? '' : `<div class="option-row"><span>数量</span>
            <div id="detail-stepper">${stepper(detailQuantity, 'detail-minus', 'detail-plus', '选购数量')}</div>
          </div>`}
        </div>`}
        <div class="purchase-actions">
          ${membership ? `<button type="button" class="button buy-button" data-action="buy-now" data-id="${product.id}">立即购买 ${icon('arrow')}</button>` :
          official ? (partner ? `<a class="button buy-button official-open" data-official-id="${product.id}" href="${esc(partner)}" target="_blank" rel="noopener noreferrer">前往${esc(product.official.brand)}开通 ${icon('arrow')}</a>` : '') : entitled ? `
          <button type="button" class="button buy-button" data-action="download-service" data-key="${esc(entitled.key)}">下载已购工具</button>
          ` : `
          <button type="button" class="button add-button" data-action="add" data-id="${product.id}">${icon('bag')} 加入购物袋</button>
          <button type="button" class="button buy-button" data-action="buy-now" data-id="${product.id}">立即购买</button>`}
        </div>
      </div>
    </section>
    <section class="detail-disclosures" aria-label="商品详情与规格">
      ${productIntroduction(product, specRows)}
      <details open class="product-specifications">
        <summary>规格参数 ${icon('chev')}</summary>
        <dl class="specs">${specs}</dl>
      </details>
    </section>
    ${feedback ? productReviews(group, feedback) : ''}
    ${related.length ? `<section class="related" aria-labelledby="related-title">
      <h2 id="related-title">相关推荐</h2>
      <div class="grid catalog-grid">${related.map(card).join('')}</div>
    </section>` : ''}
  </div>`;
}
function openHttpReport() {
  if (isFileShop || location.hash !== '#analytics' || !/^\/shop\/?$/.test(location.pathname)) return false;
  location.replace('/shop/admin/');
  return true;
}
function renderPage() {
  if (openHttpReport() || store.loading) return;
  const token = ++renderToken;
  const url = readShopRoute();
  const params = url.searchParams;
  if (params.has('view')) {
    params.delete('view');
    if (!params.has('product')) url.hash = 'catalog';
    history.replaceState(history.state, '', routePath(url));
  }
  const id = params.get('product');
  if (id && !isFileShop && /^\d+$/.test(id)) {
    const canonicalPath = routePath(url);
    if (canonicalPath !== location.pathname + location.search + location.hash)
      history.replaceState(history.state, '', canonicalPath);
  }
  const browsing = !id && (url.hash === '#catalog' ||
    [...facetKeys, 'min', 'max', 'rating', 'q', 'sort', 'edition', 'page'].some(key => params.has(key)));
  let preview;
  let pending;
  if (boot && !browseReady && browsing) {
    const axes = ['department', 'collection', 'edition'];
    const firstPage = [...params.keys()].every(key => key === 'ref' || key === 'category' || axes.includes(key) ||
      (key === 'page' && params.get(key) === '1')) && ['category', ...axes].every(key => params.getAll(key).length <= 1);
    if (firstPage) {
      const key = axes.map(axis => params.get(axis) || '').join('\n');
      const category = params.get('category');
      const onlyCategory = axes.every(axis => !params.get(axis));
      const part = category ? (onlyCategory && Object.hasOwn(boot.categoryChannels || {}, category) && boot.categoryChannels[category]) : boot.channels[key];
      if (part) {
        preview = loadedParts.get(part);
        if (!preview) pending = loadPart(part);
      } else if (!category && onlyCategory) preview = boot;
    }
  }
  if (id && boot && Number.isSafeInteger(Number(id)) && Number(id) > 0 && !detailProducts.has(Number(id)) && !loadedParts.has(detailPart(Number(id))))
    pending = ensureDetail(Number(id));
  else if (!pending && browsing && !preview && (!browseReady || (params.get('q')?.trim() && !searchReady)))
    pending = params.get('q')?.trim() ? ensureSearch() : ensureBrowse();
  if (pending) {
    main.setAttribute('aria-busy', 'true');
    // Keep server-rendered product content visible until its matching details arrive.
    if (lastRenderedUrl) main.innerHTML = '<div class="loading frame">正在加载商品…</div>';
    pending.then(() => {
      if (token === renderToken) renderPage();
    }).catch(() => { if (token === renderToken) loadingError(); });
    return;
  }
  const product = store.byId.get(Number(id));
  const view = id && product ? `${id}:${refFromUrl()}` : '';
  if (view !== lastView) {
    detailQuantity = 1;
    if (view) track('product_view', product.id);
    lastView = view;
  }
  if (id && !product) {
    main.innerHTML = /* HTML */ `<div class="error-page frame empty">
      <h2>找不到这件商品</h2>
      <a class="button line" href="${esc(shopUrl({}, 'catalog'))}" data-route>返回商城</a>
    </div>`;
  } else if (id) {
    main.innerHTML = detailPage(product);
  } else {
    main.innerHTML = browsing ? catalogPage(params, preview) : homePage();
  }
  let canonical = document.querySelector('link[rel="canonical"]');
  if (!isFileShop) {
    if (!canonical) { canonical = document.createElement('link'); canonical.rel = 'canonical'; document.head.append(canonical); }
    const clean = new URL(url.href);
    clean.searchParams.delete('ref');
    clean.hash = '';
    if (id && product) { clean.search = ''; clean.searchParams.set('product', id); }
    canonical.href = new URL(routePath(clean), location.href).href;
  }
  const sectionTitle = main.querySelector('#catalog-title')?.textContent;
  const pageName = isFileShop && location.hash === '#analytics' ? '广告记录' :
    id ? product?.title || '商品未找到' : sectionTitle;
  document.title = shopPageTitle(pageName);
  const ref = refFromUrl();
  for (const link of document.querySelectorAll('.header [data-route], .site-footer [data-route]')) {
    const target = readShopRoute(link.href);
    target.searchParams.delete('ref');
    if (link.hasAttribute('data-newest')) target.searchParams.set('edition', newestEdition);
    if (ref) target.searchParams.set('ref', ref);
    link.href = routePath(target);
  }
  searchInput.value = params.get('q') || '';
  const currentCategory = activeCategory(params, navigationGroups())?.label || params.get('department');
  for (const link of document.querySelectorAll('.channel-links a')) {
    const target = readShopRoute(link.href).searchParams;
    const active = sectionTitle && !id && !params.has('q') &&
      (target.has('category') ? target.get('category') === currentCategory :
        target.has('edition') ? target.get('edition') === params.get('edition') :
          !currentCategory && !params.has('collection') && !params.has('edition'));
    if (active) link.setAttribute('aria-current', 'page');
    else link.removeAttribute('aria-current');
  }
  main.setAttribute('aria-busy', 'false');
  lastRenderedUrl = location.href;
  if (url.hash === '#reviews-heading') main.querySelector('#reviews-heading')?.scrollIntoView({ block: 'start' });
}

function addToBag(id, quantity) {
  const product = store.byId.get(id);
  if (!product || product.deliveryType === 'official') return false;
  if (product.service?.kind === 'resource') {
    if (openOwnedResource(product)) return false;
    if (bag.some(entry => entry.id === id)) {
      notice('这份数字工具已在购物袋中');
      return false;
    }
    quantity = 1;
  }
  const ref = refFromUrl();
  const line = bag.find((entry) => entry.id === id && entry.ref === ref);
  if (!line && activeLines().length >= 100) {
    notice('购物袋已满，请分开提交订单');
    return false;
  }
  const previous = line?.quantity || 0;
  const next = Math.min(previous + quantity, 99);
  if (previous >= next) {
    notice('该商品的选购数量已达上限');
    return false;
  }
  if (line) line.quantity = next;
  else bag.push({ key: uid(), id, ref, quantity: next });
  saveBag();
  track('add_to_cart', id, next - previous, ref);
  return true;
}
function bagLine(line, review) {
  const item = store.byId.get(line.id);
  const path = esc(shopUrl({ product: item.id }));
  const title = item.familyName || item.title;
  const attributes = item.deliveryType === 'digital' ?
    '单件下载 · 当前浏览器' :
    item.deliveryType === 'official' ? '1 个月' :
    [item.option, item.color].filter(value => value && !['图片所示', '见商品图'].includes(value)).join(' / ');
  return /* HTML */ `<article class="bag-line">
    <a class="line-photo" data-route href="${path}" aria-label="查看${esc(title)}"><img src="${esc(item.image)}" alt=""></a>
    <div class="line-info">
      <h3><a class="line-title" data-route href="${path}">${esc(title)}</a></h3>
      ${attributes ? `<p class="line-attributes">${esc(attributes)}</p>` : ''}
      <div class="line-controls">
        ${review || item.service?.kind === 'resource' ? `<span class="review-quantity">数量 ${line.quantity}</span>` :
          stepper(line.quantity, 'line-minus', 'line-plus', `${title}数量`, line.key)}
        <strong class="line-price">${price(item.price * line.quantity)}</strong>
      </div>
      ${review ? '' : `<button type="button" class="remove" data-action="remove"
        data-line="${esc(line.key)}" aria-label="移除${esc(title)}">移除</button>`}
    </div>
  </article>`;
}
function checkoutLines() {
  if (!directCheckoutLine) return activeLines();
  const item = store.byId.get(directCheckoutLine.id);
  return item && (item.deliveryType !== 'official' || item.official?.priceFen) ? [directCheckoutLine] : [];
}
function serviceAccess() {
  try { return window.ShopServices?.library(localStorage); } catch { return null; }
}
function openOwnedResource(product) {
  if (product.service?.kind !== 'resource' || !serviceAccess()?.available.some(item => item.key === product.service.key)) return false;
  closeDialogs();
  bagView = 'services';
  renderBag();
  bagDialog.showModal();
  return true;
}
function serviceLibrary(access) {
  const resources = access?.available || [];
  return `<section class="service-library">
    ${resources.length ? `<ul>${resources.map(item => `<li><div><strong>${esc(item.title)}</strong>
      <small>${esc(item.format)}</small></div>
      <button type="button" class="link-button" data-action="download-service" data-key="${esc(item.key)}">下载</button></li>`).join('')}</ul>` : '<p>当前没有可领取的数字工具。</p>'}
    <button type="button" class="button line" data-action="edit-bag">返回购物袋</button></section>`;
}
function renderBag() {
  const body = document.querySelector('#bag-body');
  const heading = document.querySelector('#bag-heading');
  const review = bagView === 'checkout';
  const access = serviceAccess();
  if (bagView === 'services') {
    heading.textContent = '我的数字服务';
    body.innerHTML = serviceLibrary(access);
    return;
  }
  const libraryLink = access?.available.length ?
    '<button type="button" class="button line" data-action="services">我的数字服务</button>' : '';
  heading.textContent = review ? '确认订单' : bagView === 'done' ? '订单详情' : '购物袋';
  if (bagView === 'done') {
    const receipt = lastReceipt || readSession('receipt', null);
    body.innerHTML = /* HTML */ `<div class="bag-empty receipt">
      <span class="bag-illustration">${icon('check')}</span>
      <h3>订单已提交</h3>
      <dl class="receipt-facts">
        <div><dt>订单号</dt><dd class="order-id">${esc(receipt.number)}</dd></div>
        <div><dt>${receipt.count} 件商品</dt><dd>${price(receipt.total)}</dd></div>
        ${receipt.digital ? '<div><dt>数字权益</dt><dd>已开通至当前浏览器</dd></div>' : ''}
        ${receipt.membership ? '<div><dt>会员订单</dt><dd>待处理 · 未扣款</dd></div>' : ''}
      </dl>
      ${receipt.digital ? libraryLink : ''}
      <button type="button" class="button dark" data-action="close">继续选购 ${icon('arrow')}</button>
    </div>`;
    return;
  }
  const lines = review ? checkoutLines() : activeLines();
  if (!lines.length) {
    body.innerHTML = /* HTML */ `<div class="bag-empty">
      <span class="bag-illustration">${icon('bag')}</span>
      <h3>购物袋还是空的</h3>
      <a class="button dark" data-route href="${esc(shopUrl({}, 'catalog'))}">浏览全部商品 ${icon('arrow')}</a>
      ${libraryLink}
    </div>`;
    return;
  }
  const count = lines.reduce((sum, line) => sum + line.quantity, 0);
  const cents = lines.reduce((sum, line) => sum + Math.round(store.byId.get(line.id).price * 100) * line.quantity, 0);
  body.innerHTML = /* HTML */ `<div class="bag-lines">${lines.map(line => bagLine(line, review)).join('')}</div>
    <div class="bag-total">
      <div class="row"><span>${review ? '订单合计' : '小计'} <small>（${count} 件）</small></span><strong>${price(cents / 100)}</strong></div>
      ${review && lines.some(line => store.byId.get(line.id).official?.priceFen) ?
        '<p class="member-reference">提交后订单进入待处理状态，当前不扣款。</p>' : ''}
      <button type="button" class="button dark" data-action="${review ? 'place-order' : 'checkout'}">
        ${review ? '提交订单' : '去结算'} ${icon('arrow')}
      </button>
      ${review ? (directCheckoutLine
        ? '<button type="button" class="link-button" data-action="close">返回商品</button>'
        : '<button type="button" class="link-button" data-action="edit-bag">返回购物袋</button>') : libraryLink}
    </div>`;
}
function openBag(buyNowLine = null) {
  if (store.loading) return;
  if (!restoredItemsReady) {
    const route = location.href;
    restoreShoppingSession().then(() => {
      if (location.href === route) openBag(buyNowLine);
    }).catch(() => notice('购物袋暂时无法加载，请重试'));
    return;
  }
  closeDialogs();
  directCheckoutLine = buyNowLine;
  bagView = buyNowLine ? 'checkout' : 'bag';
  renderBag();
  bagDialog.showModal();
}
function editLine(action, key) {
  const index = bag.findIndex((line) => line.key === key);
  if (index < 0 || bagView !== 'bag') return;
  const line = bag[index];
  if (action === 'remove') bag.splice(index, 1);
  else if (action === 'line-minus') line.quantity = Math.max(1, line.quantity - 1);
  else if (line.quantity < 99) {
    line.quantity++;
    track('add_to_cart', line.id, 1, line.ref);
  }
  saveBag();
  renderBag();
  document.querySelector(`#bag-dialog [data-action="${action}"][data-line="${key}"]:not(:disabled)`)?.focus();
}
let lastReceipt;
function completeOrder(order) {
  // Persist the frozen order before clearing the bag. A restored tab can finish the same order idempotently.
  if (order.delivery) {
    try { window.ShopServices.deliver(localStorage, order.id, order.delivery); }
    catch {
      // Nothing was fulfilled or tracked. Leave the bag intact for another attempt.
      pendingOrder = null;
      saveSession('pendingOrder', null);
      notice('数字权益未能保存，请允许本站保存数据后重试');
      return false;
    }
  }
  for (const event of order.events) {
    if (!eventQueue.some((queued) => queued.event_id === event.event_id)) eventQueue.push(event);
  }
  saveSession('events', eventQueue);
  const lineKeys = new Set(order.lines);
  for (let index = bag.length - 1; index >= 0; index--)
    if (lineKeys.has(bag[index].key)) bag.splice(index, 1);
  saveBag();
  lastReceipt = order.receipt;
  saveSession('receipt', lastReceipt);
  pendingOrder = null;
  saveSession('pendingOrder', null);
  void flushEvents();
  return true;
}
async function submitMembership(order) {
  try {
    const body = {order_id: order.id, ...order.membership, amount_fen: Math.round(order.receipt.total * 100)};
    if (isFileShop) {
      const key = 'coastfield.membership.order.' + order.id;
      if (!localStorage.getItem(key)) localStorage.setItem(key, JSON.stringify({...body, status: 'pending'}));
    } else {
      const response = await fetch('/api/membership-orders', {
        method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify(body),
      });
      if (response.status === 422 || response.status === 409) {
        pendingOrder = null;
        saveSession('pendingOrder', null);
        notice('套餐或价格已更新，请刷新商品页后重试');
        return false;
      }
      if (!response.ok) throw new Error('Order submission failed');
    }
    return true;
  } catch {
    notice('订单暂未保存，请重试');
    return false;
  }
}
async function placeOrder() {
  const lines = checkoutLines();
  if (submitting || bagView !== 'checkout' || !lines.length) return;
  submitting = true;
  try {
    if (pendingOrder) {
      if (pendingOrder.membership && !await submitMembership(pendingOrder)) return;
      if (!completeOrder(pendingOrder)) return;
      bagView = 'done';
      renderBag();
      return;
    }
    const id = uid();
    const byRef = new Map();
    let count = 0;
    let cents = 0;
    const resources = new Set();
    for (const line of lines) {
      const item = store.byId.get(line.id);
      if (item.service?.kind === 'resource') resources.add(item.service.key);
      count += line.quantity;
      cents += Math.round(item.price * 100) * line.quantity;
      if (!line.ref) continue;
      if (!byRef.has(line.ref)) byRef.set(line.ref, []);
      byRef.get(line.ref).push({ product_id: line.id, quantity: line.quantity });
    }
    const events = Array.from(byRef, ([ref, items]) => ({
      tracking_id: ref,
      event: 'purchase',
      order_id: id,
      event_id: uid(),
      items,
    }));
    const receipt = {
      number: `CF-${id.replaceAll('-', '').slice(0, 12).toUpperCase()}`,
      count,
      total: cents / 100,
    };
    const delivery = resources.size ? {at: Date.now(), resources: [...resources]} : null;
    if (delivery) receipt.digital = true;
    const membership = lines.length === 1 && store.byId.get(lines[0].id).official?.priceFen ?
      {product_id: lines[0].id} : null;
    if (membership) receipt.membership = true;
    pendingOrder = { id, events, receipt, delivery, membership, lines: directCheckoutLine ? [] : lines.map((line) => line.key) };
    saveSession('pendingOrder', pendingOrder);
    if (membership && !await submitMembership(pendingOrder)) return;
    if (!completeOrder(pendingOrder)) return;
    bagView = 'done';
    if (delivery && detailProducts.has(Number(readShopRoute().searchParams.get('product')))) renderPage();
    renderBag();
    bagDialog.querySelector('#bag-body button')?.focus();
  } finally {
    submitting = false;
  }
}
function closeSearch() {
  searchPanel.hidden = true;
  searchInput.setAttribute('aria-expanded', 'false');
  searchInput.removeAttribute('aria-activedescendant');
}
function suggestedListings(terms) {
  const selected = new Map();
  for (const item of store.catalog) {
    const key = familyKey(item);
    if (selected.has(key) || !matches(item, terms)) continue;
    // Prefer a featured SKU only when that SKU also matches the shopper's query.
    const featured = !item.featured && store.families.get(item.family)?.find(variant => variant.featured && matches(variant, terms));
    selected.set(key, featured || item);
    if (selected.size === 5) break;
  }
  return [...selected.values()];
}
function suggestions() {
  const query = searchInput.value.trim();
  if (!query || store.loading) {
    closeSearch();
    return;
  }
  if (!searchReady) {
    searchInput.removeAttribute('aria-activedescendant');
    suggestionList.replaceChildren();
    ensureSearch().then(() => {
      if (document.activeElement === searchInput && searchInput.value.trim() === query) suggestions();
    }).catch(() => { if (searchInput.value.trim() === query) closeSearch(); });
    return;
  }
  const terms = searchTerms(query);
  const results = suggestedListings(terms);
  searchInput.removeAttribute('aria-activedescendant');
  suggestionList.innerHTML = results.map((product, i) => `<a class="suggest" data-route
      href="${esc(shopUrl({ product: product.id }))}" id="search-option-${i}" role="option" aria-selected="false" tabindex="-1">
      <img src="${esc(product.image)}" alt="">
      <span class="suggest-copy"><strong>${esc(product.familyName || product.title)}</strong><small>${esc(product.collection)}</small></span>
      <span class="suggest-price">${esc(itemPrice(product))}</span>
    </a>`).join('');
  const status = document.querySelector('#search-status');
  status.className = results.length ? 'sr-only' : 'search-empty';
  status.textContent = results.length ? `${results.length} 个商品建议` : '没有找到商品';
  searchPanel.hidden = false;
  searchInput.setAttribute('aria-expanded', 'true');
}
function selectSuggestion(event) {
  if (event.isComposing || event.keyCode === 229) return;
  if (event.key === 'Escape' && !searchPanel.hidden) {
    event.preventDefault();
    closeSearch();
    return;
  }
  if (event.key === 'Enter') {
    const id = searchInput.getAttribute('aria-activedescendant');
    if (id) {
      event.preventDefault();
      document.getElementById(id)?.click();
      main.focus({ preventScroll: true });
    }
    return;
  }
  if (!['ArrowDown', 'ArrowUp'].includes(event.key)) return;
  if (searchPanel.hidden) suggestions();
  const options = [...suggestionList.querySelectorAll('[role="option"]')];
  if (searchPanel.hidden || !options.length) return;
  event.preventDefault();
  const active = options.findIndex(option => option.id === searchInput.getAttribute('aria-activedescendant'));
  const direction = event.key === 'ArrowDown' ? 1 : -1;
  const next = active < 0 ? (direction > 0 ? 0 : options.length - 1) :
    (active + direction + options.length) % options.length;
  options.forEach((opt, i) => opt.setAttribute('aria-selected', String(i === next)));
  searchInput.setAttribute('aria-activedescendant', options[next].id);
  options[next].scrollIntoView({ block: 'nearest' });
}
// A brief dwell avoids loading detail data for every card the pointer crosses.
let detailIntentTimer;
function scheduleDetailIntent(event) {
  const touch = event.type === 'pointerdown';
  if (touch && (event.pointerType !== 'touch' || !event.isPrimary)) return;
  if (event.type === 'pointerover' && event.pointerType === 'touch') return;
  const anchor = event.target.closest?.('a[data-route][href]');
  if (!anchor || anchor.contains(event.relatedTarget)) return;
  clearTimeout(detailIntentTimer);
  detailIntentTimer = setTimeout(() => {
    if (!anchor.isConnected || document.hidden || pendingParts.size) return;
    if (event.type === 'focusin' && document.activeElement !== anchor) return;
    if (event.type === 'pointerover' && !anchor.matches(':hover')) return;
    const connection = navigator.connection;
    if (connection?.saveData || ['slow-2g', '2g', '3g'].includes(connection?.effectiveType)) return;
    const route = readShopRoute(anchor.href);
    if (route.origin !== location.origin || route.protocol !== location.protocol) return;
    if (isFileShop ? route.pathname !== location.pathname : !/^\/shop\/(?:products\/\d+\/?)?$/.test(route.pathname)) return;
    const sku = Number(route.searchParams.get('product'));
    // Navigation shares this shard request and can retry a failed background load.
    if (Number.isSafeInteger(sku) && sku > 0) ensureDetail(sku).catch(() => {});
  }, touch ? 60 : 110);
}
if (boot) {
  for (const name of ['pointerover', 'focusin', 'pointerdown'])
    document.addEventListener(name, scheduleDetailIntent, { passive: true });
  document.addEventListener('pointercancel', () => clearTimeout(detailIntentTimer), { passive: true });
}
document.addEventListener('click', trackOfficialLink);
document.addEventListener('auxclick', trackOfficialLink);
document.addEventListener('click', (event) => {
  if (!(event.target instanceof Element)) return;
  if (isFileShop && event.target.closest('.skip-link[href="#main"]')) {
    event.preventDefault();
    main.focus();
    return;
  }
  const anchor = event.target.closest('a[data-route]');
  if (anchor) {
    if (event.button || event.metaKey || event.ctrlKey || event.altKey || event.shiftKey || store.loading)
      return;
    event.preventDefault();
    const chosenCategory = categoryMenu.contains(anchor);
    const chosenFilters = anchor.closest('.collection-selected');
    const chipIndex = chosenFilters ? [...chosenFilters.querySelectorAll('.filter-chip')].indexOf(anchor) : -1;
    // Rebuild variant routes from the current URL so pre-rendered links carry the visitor's referral.
    if (anchor.hasAttribute('data-variant')) {
      const url = readShopRoute();
      url.searchParams.set('product', anchor.dataset.variant);
      navigate(routePath(url), { state: history.state, scrollToTop: false });
      main.querySelector('[data-variant][aria-current="true"]')?.focus({preventScroll: true});
      return;
    }
    navigate(routePath(readShopRoute(anchor.href)));
    if (chosenCategory) main.focus({ preventScroll: true });
    if (chosenFilters) {
      const chips = main.querySelectorAll('.filter-chip');
      const next = chips[Math.min(chipIndex, chips.length - 1)] || main.querySelector('.filter-trigger');
      next?.focus({ preventScroll: true });
    }
    return;
  }
  const button = event.target.closest('button[data-action]');
  if (!button) return;
  const action = button.dataset.action;
  if (boot && main.contains(button) && main.getAttribute('aria-busy') === 'true') {
    const route = location.href;
    const id = Number(readShopRoute().searchParams.get('product'));
    if (id > 0 && !detailProducts.has(id)) {
      // A pre-rendered product can receive a click before the detail shard arrives.
      const fields = Object.entries(button.dataset);
      ensureDetail(id).then(() => {
        if (location.href !== route) return;
        const replacement = [...main.querySelectorAll('button[data-action]')].find(control =>
          fields.every(([key, value]) => control.dataset[key] === value));
        if (replacement && replacement !== button) replacement.click();
      }).catch(() => notice('商品暂时无法加载，请重试'));
      return;
    }
  }
  if (action === 'filters') openFilters(button.dataset.section);
  if (action === 'close') closeDialogs();
  if (action === 'bag') openBag();
  if (action === 'services') {
    bagView = 'services';
    renderBag();
    bagDialog.querySelector('#bag-body button')?.focus();
  }
  if (action === 'download-service') {
    try {
      if (!window.ShopServices.download(localStorage, button.dataset.key)) {
        renderBag();
        notice('当前工具的领取权限已到期');
      }
    } catch { notice('下载未完成，请重试'); }
  }
  if (action === 'buy-now') {
    const id = Number(button.dataset.id);
    const item = store.byId.get(id);
    if (item?.official?.priceFen) openBag({id, quantity: 1, ref: refFromUrl()});
    else if (item && item.deliveryType !== 'official' && !openOwnedResource(item)) openBag({id, quantity: item.service?.kind === 'resource' ? 1 : detailQuantity, ref: refFromUrl()});
  }
  if (action === 'show-reviews') {
    const url = readShopRoute();
    url.hash = 'reviews-heading';
    history.replaceState(history.state, '', routePath(url));
    const heading = document.querySelector('#reviews-heading');
    heading.focus({ preventScroll: true });
    heading.scrollIntoView({ block: 'start' });
  }
  if (action === 'review-filter') changeReviews(button, Number(button.dataset.stars), 1);
  if (action === 'review-page') changeReviews(button, null, Number(button.dataset.page));
  if (action === 'photo') {
    const target = document.querySelector('#product-photo');
    target.src = button.dataset.image;
    target.alt = button.dataset.alt;
    for (const choice of document.querySelectorAll('.photo-choice'))
      choice.setAttribute('aria-pressed', String(choice === button));
  }
  if (action === 'add' || action === 'quick-add') {
    if (addToBag(Number(button.dataset.id), action === 'add' ? detailQuantity : 1)) {
      if (action === 'add') openBag();
      else notice('已加入购物袋');
    }
  }
  if (action === 'detail-minus' || action === 'detail-plus') {
    detailQuantity = Math.min(99, Math.max(1, detailQuantity + (action === 'detail-plus' ? 1 : -1)));
    const el = document.querySelector('#detail-stepper');
    el.innerHTML = stepper(detailQuantity, 'detail-minus', 'detail-plus', '选购数量');
    el.querySelector(`[data-action="${action}"]:not(:disabled)`)?.focus();
  }
  if (['remove', 'line-minus', 'line-plus'].includes(action)) editLine(action, button.dataset.line);
  if (action === 'checkout' || action === 'edit-bag') {
    bagView = action === 'checkout' ? 'checkout' : 'bag';
    renderBag();
    document.querySelector('#bag-body .bag-total .button')?.focus();
  }
  if (action === 'place-order') placeOrder();
  if (action === 'retry') store.loading ? void loadCatalog() : renderPage();
});
document.addEventListener('change', (event) => {
  if (event.target.id === 'product-variant') {
    const url = readShopRoute();
    url.searchParams.set('product', event.target.value);
    navigate(routePath(url), { state: history.state, scrollToTop: false });
    document.querySelector('#product-variant')?.focus({ preventScroll: true });
    return;
  }
  if (event.target.id === 'reviews-page') {
    changeReviews(event.target, null, Number(event.target.value));
    return;
  }
  if (event.target.id !== 'sort') return;
  const filters = catalogFilters(readShopRoute().searchParams);
  navigate(shopUrl({ ...filters, sort: event.target.value }, 'catalog'));
  main.querySelector('#sort')?.focus({ preventScroll: true });
});
searchInput.addEventListener('input', suggestions);
searchInput.addEventListener('focus', suggestions);
searchInput.addEventListener('click', () => { if (searchPanel.hidden) suggestions(); });
searchInput.addEventListener('keydown', selectSuggestion);
searchBox.addEventListener('focusout', event => {
  if (!searchBox.contains(event.relatedTarget)) closeSearch();
});
document.addEventListener('pointerdown', event => {
  if (!searchPanel.hidden && !searchBox.contains(event.target)) closeSearch();
  if (categoryNav.open && !categoryNav.contains(event.target)) categoryNav.open = false;
});
main.addEventListener('submit', (event) => {
  if (!event.target.matches('[data-page-jump]')) return;
  event.preventDefault();
  const filters = catalogFilters(readShopRoute().searchParams);
  navigate(shopUrl({ ...filters, page: new FormData(event.target).get('page') }, 'catalog'));
});
document.querySelector('#search-form').addEventListener('submit', (event) => {
  event.preventDefault();
  navigate(shopUrl({ q: searchInput.value.trim() }, 'catalog'));
  main.focus({ preventScroll: true });
});
bagDialog.addEventListener('click', event => {
  if (event.target !== bagDialog) return;
  const box = bagDialog.getBoundingClientRect();
  if (event.clientX < box.left || event.clientX > box.right ||
      event.clientY < box.top || event.clientY > box.bottom) bagDialog.close();
});
window.addEventListener('popstate', () => {
  closeDialogs();
  renderPage();
});
window.addEventListener('hashchange', () => {
  if (openHttpReport()) return;
  if (isFileShop && location.hash.startsWith('#/') && lastRenderedUrl !== location.href) {
    closeDialogs();
    renderPage();
  }
});
window.addEventListener('online', flushEvents);
window.addEventListener('pagehide', () => {
  if (location.protocol === 'file:') return flushOfflineEvents();
  if (!navigator.sendBeacon) return;
  for (const event of eventQueue) {
    const payload = new Blob([JSON.stringify(event)], { type: 'application/json' });
    if (!navigator.sendBeacon('/api/ad-events', payload)) break;
  }
});
function loadingError() {
  main.setAttribute('aria-busy', 'false');
  main.innerHTML = '<div class="error-page frame empty"><h2>商品暂时无法加载</h2><button class="button line" type="button" data-action="retry">重新加载</button></div>';
}

function loadPart(name) {
  if (loadedParts.has(name)) return Promise.resolve();
  if (pendingParts.has(name)) return pendingParts.get(name).promise;
  let receive, fail;
  const promise = new Promise((resolve, reject) => { receive = resolve; fail = reject; });
  pendingParts.set(name, { promise, receive });
  const script = document.createElement('script');
  script.src = shopAssets + 'data/' + boot.revision + '/' + name + '.js';
  script.onload = script.onerror = () => {
    script.remove();
    pendingParts.delete(name);
    if (!loadedParts.has(name)) fail(new Error('商品资源暂时不可用'));
  };
  document.head.append(script);
  return promise;
}
function compactRows(rows) {
  return rows.map(row => {
    const item = {};
    row.forEach((value, i) => { if (value != null) item[boot.fields[i]] = value; });
    item.image = shopAssets + item.image;
    return item;
  });
}
function installListings(rows, departments) {
  store.catalog = rows;
  store.departments = new Map(departments.map(name => [name, new Set()]));
  store.byId = new Map();
  store.families = new Map();
  for (const product of rows) {
    const item = detailProducts.get(product.id) || product;
    store.byId.set(item.id, item);
    const department = departmentOf(item);
    if (!store.departments.has(department)) store.departments.set(department, new Set());
    store.departments.get(department).add(item.collection);
    if (item.family) {
      if (!store.families.has(item.family)) store.families.set(item.family, []);
      store.families.get(item.family).push(item);
    }
  }
  store.listings = groupListings(rows);
}
function installDetails(records, compact = false) {
  const families = new Map();
  for (const item of records) {
    if (!compact && isFileShop) {
      item.image = item.image.replace(/^\/shop\//, './');
      for (const photo of item.gallery || []) photo.image = photo.image.replace(/^\/shop\//, './');
    }
    if (compact && detailProducts.has(item.id)) continue;
    if (!compact) detailProducts.set(item.id, item);
    store.byId.set(item.id, item);
    if (!item.family) continue;
    if (!families.has(item.family)) families.set(item.family, []);
    families.get(item.family).push(item);
  }
  for (const [key, group] of families) store.families.set(key, group);
}
function detailPart(id) {
  return 'detail-' + (boot.overrides[id] ?? id % boot.shards);
}
function ensureDetail(id) {
  if (!boot || detailProducts.has(id) || !Number.isSafeInteger(id) || id <= 0) return Promise.resolve();
  return loadPart(detailPart(id));
}
function ensureBrowse() {
  return browseReady ? Promise.resolve() : loadPart('browse');
}
function ensureSearch() {
  return searchReady ? Promise.resolve() : Promise.all([ensureBrowse(), loadPart('search')]).then(() => {
    if (searchReady) return;
    const fields = loadedParts.get('search');
    store.catalog.forEach((item, i) => {
      const [identity, brands, extra] = fields[i];
      const brand = brandLabel(item.brand);
      store.search.set(item.id, searchText([identity, brands, brand, brand.replace(/\s+/g, ''),
        departmentOf(item), categoryByCollection.get(item.collection), item.collection, extra].join(' ')));
    });
    loadedParts.set('search', true);
    searchReady = true;
  });
}
window.CoastfieldData = {
  receive(revision, name, data) {
    const pending = pendingParts.get(name);
    if (!pending || revision !== boot.revision) return;
    if (name === 'browse') {
      installListings(compactRows(data), boot.departments);
      browseReady = true;
    } else if (name.startsWith('channel-')) {
      if (!browseReady) installDetails(compactRows(data.rows), true);
      loadedParts.set(name, {first: data.first, total: data.total});
    } else if (name !== 'search') installDetails(data);
    if (!loadedParts.has(name)) loadedParts.set(name, name === 'search' ? data : true);
    pending.receive();
  },
  async hasProduct(id) {
    if (!Number.isSafeInteger(id) || id <= 0) return false;
    if (!store.byId.has(id)) await ensureDetail(id);
    return store.byId.has(id);
  },
};

function restoreShoppingSession() {
  if (restoredItemsReady) return Promise.resolve();
  if (restoration) return restoration;
  const ids = new Set(bag.map(line => line.id));
  for (const event of [...eventQueue, ...(pendingOrder?.events || [])]) {
    if (event.offlineRecord) continue;
    for (const item of event.items || [event]) ids.add(item.product_id);
  }
  const missing = [...ids].filter(id => !store.byId.has(id));
  function finish() {
    restoredItemsReady = true;
    if (pendingOrder && !pendingOrder.membership) completeOrder(pendingOrder);
    saveBag();
    void flushEvents();
  }
  if (!missing.length || browseReady) {
    finish();
    return Promise.resolve();
  }
  restoration = (missing.length > 6 ? ensureBrowse() : Promise.all(missing.map(ensureDetail)))
    .then(finish).finally(() => { restoration = null; });
  return restoration;
}

async function loadCatalog() {
  try {
    if (boot) {
      newestEdition = boot.edition;
      installListings(compactRows(boot.rows), boot.departments);
      const initial = document.getElementById('shop-initial-product')?.textContent;
      if (initial) {
        try {
          const group = JSON.parse(initial);
          const sku = Number(readShopRoute().searchParams.get('product'));
          if (Array.isArray(group) && group.some(item => item?.id === sku)) installDetails(group);
        } catch { /* Load the versioned detail shard if the embedded group is incomplete. */ }
      }
    } else {
      // Existing unpacked copies and an older server can still supply their single catalogue.
      let records = window.COASTFIELD_CATALOG;
      if (!records) {
        const response = await fetch(shopAssets + 'catalog.json');
        if (!response.ok) throw new Error('商品目录暂时不可用');
        records = await response.json();
      }
      const stockedEditions = new Set(records.map(item => item.edition));
      newestEdition = ['market', 'essentials', 'discovery'].find(edition => stockedEditions.has(edition)) || 'expansion';
      installListings(records, [...new Set(records.map(item => item.department).filter(Boolean))]);
      for (const item of records) {
        const brands = [item.brand, item.specs?.['品牌'], item.specs?.['原始商品品牌']].filter(Boolean);
        const brand = brandLabel(brands[0]);
        store.search.set(item.id, searchText([item.title, item.familyName, item.option, item.nameEn, item.model,
          ...brands, brand, brand.replace(/\s+/g, ''), departmentOf(item), categoryByCollection.get(item.collection), item.collection, item.category,
          item.description, ...(item.keywords || [])].join(' ')));
      }
      browseReady = searchReady = true;
    }
    store.loading = false;
    renderPage();
    if (categoryNav.open) showNavigationGroups();
    void restoreShoppingSession().catch(() => {});
  } catch {
    loadingError();
  }
}
if (!openHttpReport()) void loadCatalog();
