'use strict';

const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');
const { parseArgs } = require('node:util');
const { gzipSync } = require('node:zlib');

const source = path.join(__dirname, 'public', 'shop');
const read = name => fs.readFileSync(path.join(source, name), 'utf8');

function readBootstrap() {
  const script = read('index.html').match(/src="\/shop\/(data\/[\w-]+\/bootstrap\.js)"/)?.[1];
  if (!script) throw new Error('Build the shop bootstrap before pre-rendering storefront pages');
  const context = { window: {} };
  vm.runInNewContext(read(script), context);
  return context.window.COASTFIELD_BOOT;
}

async function storefront(products, origin, boot = readBootstrap()) {
  // Run the published storefront with a read-only in-memory catalogue. The build and
  // the interactive page use the same grouping, presentation and review functions.
  const element = { dataset: {}, addEventListener() {}, setAttribute() {}, querySelector: () => null };
  const document = {
    documentElement: { hasAttribute: () => false },
    querySelector: () => element, querySelectorAll: () => [], addEventListener() {},
  };
  const page = vm.createContext({
    URL, history: { state: null }, location: new URL('/shop/', origin), document,
    window: { addEventListener() {}, COASTFIELD_NAVIGATION: boot.navigation,
      ShopFeedback: require(path.join(source, 'shop-feedback.js')) },
    fetch: async () => ({ ok: true, json: async () => products }),
    clearTimeout,
  });
  vm.runInContext(read('shop.js'), page, { filename: 'shop.js' });
  await new Promise(resolve => setImmediate(resolve));
  if (vm.runInContext('store.catalog.length', page) !== products.length)
    throw new Error('Storefront did not initialize the complete catalog');
  return page;
}

function cssSection(css, start, end) {
  const from = start ? css.indexOf(start) : 0;
  const to = end ? css.indexOf(end, from + 1) : css.length;
  if (from < 0 || to < 0) throw new Error('Storefront stylesheet section missing: ' + (from < 0 ? start : end));
  return css.slice(from, to);
}

function firstScreenStyles() {
  const base = read('shop.css'), detail = read('detail.css'), catalog = read('catalog.css');
  const shared = cssSection(base, null, '\n.home {');
  const buttons = cssSection(base, '\n.button {', '\ndialog {');
  const responsive = cssSection(base, '@media (max-width: 960px)', null);
  // The first product row is visible below the homepage banner on initial paint.
  const cards = cssSection(catalog, '\n.grid.catalog-grid {', '\n.catalog-pagination {') +
    cssSection(catalog, '@media (max-width: 1024px)', null);
  const compact = css => css.replace(/\/\*[\s\S]*?\*\//g, '').replace(/\s+/g, ' ').trim();
  return {
    channel: compact(shared + buttons + responsive + catalog),
    home: compact(shared + cssSection(base, '\n.home {', '\n.editorial-strip {') + responsive + cards),
    product: compact(shared + buttons + responsive + cssSection(detail, null, '\n.product-feedback {') +
      cssSection(detail, '@media (max-width: 860px)', null)),
  };
}

function htmlTemplate(index, styles) {
  const stylesheets = [...index.matchAll(/<link rel="stylesheet" href="[^"]+"\s*\/?>/g)].map(m => m[0]);
  if (!stylesheets.some(link => link.includes('/shop/shop.css?')) || !index.includes('id="main"'))
    throw new Error('Storefront shell has changed');
  // Above-the-fold geometry is available before the other route/drawer CSS downloads.
  let head = index.replace(/<link rel="stylesheet" href="[^"]+"\s*\/?>/g, link =>
    link.replace('rel="stylesheet"', `rel="stylesheet" media="print" onload="this.media='all'"`));
  head = head.replace(stylesheets[0].split(' href=')[0] + ' media=', match =>
    '<style>' + styles + '</style>\n  ' + match);
  if (!head.includes('<style>')) throw new Error('Failed to include first-screen styles');
  head = head.replace('</head>', '<noscript>' + stylesheets.join('') + '</noscript></head>');
  return head;
}

function pageRenderer(page, origin) {
  return function html(shell, content, route, photo, title, marker, data = '') {
    const early = '<link rel="preload" as="image" fetchpriority="high" href="' + page.esc(photo) + '" />\n  ' +
      '<link rel="canonical" href="' + page.esc(new URL(route, origin).href) + '" />';
    return shell.replace(/<title>[^<]*<\/title>/, () => early + '\n  <title>' + page.esc(page.shopPageTitle(title)) + '</title>')
      .replace(/<main\b[^>]*>[\s\S]*?<\/main>/, () =>
        '<main id="main" tabindex="-1" aria-busy="false" ' + marker + '>' + content + '</main>' + data);
  };
}

async function build(output, origin, gzip) {
  const products = JSON.parse(read('catalog.json'));
  const page = await storefront(products, origin);
  const groups = new Map();
  for (const p of products) {
    const key = p.family || p.id;
    if (!groups.has(key)) groups.set(key, []);
    groups.get(key).push(p);
  }
  const style = firstScreenStyles(), index = read('index.html');
  const productTemplate = htmlTemplate(index, style.product), homeTemplate = htmlTemplate(index, style.home);
  fs.mkdirSync(path.join(output, 'products'), { recursive: true });
  let bytes = 0, compressed = 0;
  function emit(name, document) {
    fs.writeFileSync(path.join(output, name), document);
    bytes += Buffer.byteLength(document);
    if (gzip) {
      const packed = gzipSync(document, { level: 5 });
      fs.writeFileSync(path.join(output, name + '.gz'), packed);
      compressed += packed.length;
    }
  }
  const html = pageRenderer(page, origin);
  const home = page.homePage();
  const hero = home.match(/<img\b[^>]*\bsrc="([^"]+)"[^>]*fetchpriority="high"/)?.[1];
  if (!hero) throw new Error('Homepage hero image is missing');
  emit('home.html', html(homeTemplate, home, '/shop/', hero, '', 'data-ssr-home'));
  for (const p of products) {
    const group = groups.get(p.family || p.id);
    const initial = JSON.stringify(group).replaceAll('<', '\\u003c');
    const payload = '<script type="application/json" id="shop-initial-product">' + initial + '</script>';
    emit('products/' + p.id + '.html', html(productTemplate, page.detailPage(p), '/shop/products/' + p.id,
      p.image, p.title, 'data-ssr-product="' + p.id + '"', payload));
  }
  const entries = products.map(p => '<url><loc>' + origin + '/shop/products/' + p.id + '</loc></url>');
  emit('sitemap.xml', '<?xml version="1.0" encoding="UTF-8"?>\n' +
    '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">\n' + entries.join('\n') + '\n</urlset>\n');
  console.log(JSON.stringify({ home: 1, skus: products.length, bytes, gzipBytes: gzip ? compressed : undefined, output }));
}

module.exports = { source, read, readBootstrap, storefront, firstScreenStyles, htmlTemplate, pageRenderer };

if (require.main === module) {
  const { values, positionals } = parseArgs({
    allowPositionals: true, options: { origin: { type: 'string' }, gzip: { type: 'boolean' } },
  });
  if (positionals.length !== 1 || !values.origin || !/^https?:$/.test(new URL(values.origin).protocol)) {
    throw new Error('Usage: node build_shop_pages.cjs <output-shop-dir> --origin https://your-shop.example [--gzip]');
  }
  build(path.resolve(positionals[0]), new URL(values.origin).origin, values.gzip).catch(error => {
    console.error(error);
    process.exitCode = 1;
  });
}
