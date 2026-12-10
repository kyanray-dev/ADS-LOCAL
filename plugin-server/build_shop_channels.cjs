'use strict';

const fs = require('node:fs');
const path = require('node:path');
const { parseArgs } = require('node:util');
const { gzipSync } = require('node:zlib');
const { source, read, readBootstrap, storefront, firstScreenStyles, htmlTemplate, pageRenderer } = require('./build_shop_pages.cjs');

function querySpellings(entries) {
  const variants = new Set();
  for (const pairs of [entries, [...entries].reverse()]) {
    variants.add(new URLSearchParams(pairs).toString());
    variants.add(pairs.map(([key, value]) => encodeURIComponent(key) + '=' + encodeURIComponent(value)).join('&'));
  }
  return variants;
}

async function build(output, mapPath, origin) {
  const shell = read('index.html');
  const boot = readBootstrap();
  const page = await storefront(JSON.parse(read('catalog.json')), origin, boot);
  const template = htmlTemplate(shell, firstScreenStyles().channel), html = pageRenderer(page, origin);
  fs.mkdirSync(output, { recursive: true });
  fs.mkdirSync(path.dirname(mapPath), { recursive: true });
  const mappings = new Map();
  let pages = 0, gzipBytes = 0;
  function emitChannel(entries, chunk, title) {
    const params = new URLSearchParams(entries);
    const route = '/shop/?' + params.toString();
    const content = page.catalogPage(params).replace('loading="lazy"', 'loading="eager" fetchpriority="high"');
    const photo = content.match(/<img\b[^>]*src="([^"]+)"/)?.[1];
    if (!photo) throw new Error('Channel first page is empty: ' + route);
    const part = '/shop/data/' + boot.revision + '/' + chunk + '.js';
    const head = template.replace('</title>', '</title>\n  <link rel="preload" as="script" href="' + part + '" />');
    const document = html(head, content, route, photo, title, 'data-ssr-channel');
    const filename = String(pages++) + '.html';
    const packed = gzipSync(document, { level: 5 });
    fs.writeFileSync(path.join(output, filename), document);
    fs.writeFileSync(path.join(output, filename + '.gz'), packed);
    gzipBytes += packed.length;
    for (const query of querySpellings(entries)) {
      if (mappings.has(query)) throw new Error('Duplicate channel query: ' + query);
      mappings.set(query, '/shop/_channels/' + filename);
    }
  }
  for (const [signature, chunk] of Object.entries(boot.channels)) {
    const [department, collection, edition] = signature.split('\n');
    const entries = Object.entries({ department, collection, edition }).filter(([, value]) => value);
    emitChannel(entries, chunk, collection || department || (edition === boot.edition ? '新品' : '往期上新'));
  }
  for (const [category, chunk] of Object.entries(boot.categoryChannels)) {
    emitChannel([['category', category]], chunk, category);
  }
  // nginx plain-string map keys are case-insensitive. Anchored, case-sensitive
  // expressions preserve URL query semantics and reject tracking, sorting and pagination parameters.
  const lines = ['# Include inside: map $args $shop_channel { default ""; include ...; }'];
  for (const [query, target] of mappings) {
    const literal = query.replace(/[.*+?^${}()|[\]\\]/g, char => '\\' + char);
    lines.push('~^' + literal + '$ ' + target + ';');
  }
  fs.writeFileSync(mapPath, lines.join('\n') + '\n');
  console.log(JSON.stringify({ pages, matchedQueries: mappings.size, gzipBytes, output, mapPath }));
}

const { values, positionals } = parseArgs({
  allowPositionals: true, options: { origin: { type: 'string' }, map: { type: 'string' } },
});
if (positionals.length > 1 || !values.origin || !/^https?:$/.test(new URL(values.origin).protocol)) {
  throw new Error('Usage: node build_shop_channels.cjs [output-channel-dir] --origin https://your-shop.example [--map nginx-map-file]');
}
const output = path.resolve(positionals[0] || path.join(source, '_channels'));
const mapPath = path.resolve(values.map || path.join(output, 'nginx-shop-channels.map'));
build(output, mapPath, new URL(values.origin).origin).catch(error => { console.error(error); process.exitCode = 1; });
