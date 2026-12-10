'use strict';

(() => {
  if (location.protocol !== 'file:') return;

  // Some browsers share file storage between documents. Keep each extracted copy independent.
  const prefix = 'coastfield.attribution.v1:' + location.pathname + ':';
  const uuid = /^[0-9a-f]{8}-(?:[0-9a-f]{4}-){3}[0-9a-f]{12}$/i;
  const eventNames = { product_view: '商品浏览', official_click: '前往品牌官网', add_to_cart: '加入购物袋', purchase: '提交订单' };
  const money = new Intl.NumberFormat('zh-CN', { style: 'currency', currency: 'CNY' });
  const dates = new Intl.DateTimeFormat('zh-CN', { dateStyle: 'short', timeStyle: 'medium', hour12: false });
  let storageIssue = false;
  let report;
  let source = '';
  let rows = [];
  let refreshFrame = 0;

  function invalid() {
    const error = new Error('无效的购物事件');
    error.permanent = true;
    throw error;
  }

  function snapshot(event, products) {
    if (!Object.hasOwn(eventNames, event.event) || !uuid.test(event.tracking_id) || !uuid.test(event.event_id)) invalid();
    const purchase = event.event === 'purchase';
    const items = purchase ? event.items : [event];
    if (!items?.length || (purchase && !uuid.test(event.order_id))) invalid();
    const lines = items.map(item => {
      const product = products.get(item.product_id);
      if (!product || !Number.isInteger(item.quantity) || item.quantity < 1) invalid();
      if (product.deliveryType === 'official') {
        if ((purchase && (items.length !== 1 || item.quantity !== 1 || !Number.isFinite(product.price))) ||
            event.event === 'add_to_cart') invalid();
      } else if (event.event === 'official_click' || !Number.isFinite(product.price)) invalid();
      return {
        product_id: product.id,
        title: product.familyName || product.title,
        variant: [product.option, product.color].filter(v => v && !['图片所示', '见商品图'].includes(v)).join(' / '),
        unit_price_fen: product.price == null ? null : Math.round(product.price * 100),
        quantity: item.quantity,
      };
    });
    return {
      occurred_at: new Date().toISOString(), event: event.event, tracking_id: event.tracking_id,
      event_id: event.event_id, order_id: purchase ? event.order_id : '', lines,
      amount_fen: purchase ? lines.reduce((sum, line) => sum + line.quantity * line.unit_price_fen, 0) : 0,
    };
  }

  function record(entry) {
    // Separate keys for simultaneous tabs; retrying the same share of an order never adds a second sale.
    const key = prefix + entry.tracking_id + ':' + entry.event + ':' + (entry.order_id || entry.event_id);
    try {
      if (!localStorage.getItem(key)) localStorage.setItem(key, JSON.stringify(entry));
      storageIssue = false;
    } catch (error) {
      storageIssue = true;
      throw error;
    } finally {
      queueRefresh();
    }
  }

  function queueRefresh() {
    if (!report || refreshFrame) return;
    refreshFrame = requestAnimationFrame(() => {
      refreshFrame = 0;
      if (report) showRecords();
    });
  }

  function readAll() {
    const entries = [];
    for (let i = 0; i < localStorage.length; i++) {
      const key = localStorage.key(i);
      if (!key?.startsWith(prefix)) continue;
      const stored = localStorage.getItem(key);
      if (stored) entries.push(JSON.parse(stored));
    }
    return entries.sort((a, b) => b.occurred_at.localeCompare(a.occurred_at) || a.event_id.localeCompare(b.event_id));
  }

  function receipt(orderId) {
    return orderId ? 'CF-' + orderId.replaceAll('-', '').slice(0, 12).toUpperCase() : '';
  }

  function quote(value) {
    let s = String(value ?? '');
    if (/^\s*[=+@-]|^[\t\r\n]/.test(s)) s = "'" + s;
    return '"' + s.replaceAll('"', '""') + '"';
  }

  function csv(entries) {
    const headers = ['记录时间（UTC）', '事件', '广告来源（ref）', '事件ID', '订单ID', '订单号', '商品SKU', '商品名称',
      '规格', '数量', '单价（元）', '归因提交金额（元）', '归因提交金额（分）'];
    const data = [headers.map(quote).join(',')];
    for (const entry of entries) {
      for (const line of entry.lines) {
        const purchase = entry.event === 'purchase';
        const cents = line.quantity * line.unit_price_fen;
        data.push([entry.occurred_at, entry.event, entry.tracking_id, entry.event_id, entry.order_id,
          receipt(entry.order_id), line.product_id, line.title, line.variant, line.quantity,
          line.unit_price_fen == null ? '' : (line.unit_price_fen / 100).toFixed(2),
          purchase ? (cents / 100).toFixed(2) : '', purchase ? cents : '']
          .map(quote).join(','));
      }
    }
    return '\uFEFF' + data.join('\r\n') + '\r\n';
  }

  function exportFile() {
    const blob = new Blob([csv(rows)], { type: 'text/csv;charset=utf-8' });
    const url = URL.createObjectURL(blob);
    const a = document.createElement('a');
    a.href = url;
    a.download = '有点东西-广告记录-' + new Date().toISOString().slice(0, 10) + '.csv';
    report.append(a);
    a.click();
    a.remove();
    setTimeout(() => URL.revokeObjectURL(url), 10000);
  }

  function element(tag, text) {
    const node = document.createElement(tag);
    if (text !== undefined) node.textContent = text;
    return node;
  }

  function showRecords() {
    const status = report.querySelector('[data-status]');
    const filter = report.querySelector('select');
    let records;
    try {
      records = readAll();
    } catch {
      records = [];
      storageIssue = true;
    }
    status.hidden = !storageIssue;
    const sources = [...new Set(records.map(r => r.tracking_id))].sort();
    if (!sources.includes(source)) source = '';
    filter.replaceChildren(new Option('全部来源', ''), ...sources.map(ref => new Option(ref, ref)));
    filter.value = source;
    rows = source ? records.filter(r => r.tracking_id === source) : records;
    const orders = rows.filter(r => r.event === 'purchase');
    const counts = [
      rows.filter(r => r.event === 'product_view').length,
      rows.filter(r => r.event === 'add_to_cart').length,
      new Set(orders.map(r => r.order_id)).size,
      money.format(orders.reduce((sum, r) => sum + r.amount_fen, 0) / 100),
      new Set(rows.filter(r => r.event === 'official_click').map(r => r.tracking_id)).size,
    ];
    report.querySelectorAll('dd').forEach((node, i) => { node.textContent = counts[i]; });
    report.querySelector('[data-export]').disabled = !rows.length;
    const tbody = report.querySelector('tbody');
    const fragment = document.createDocumentFragment();
    for (const entry of rows.slice(0, 100)) {
      const tr = element('tr');
      const lines = element('td');
      for (const line of entry.lines) {
        lines.append(element('div', line.title + (line.variant ? ' · ' + line.variant : '') + ' × ' + line.quantity));
      }
      tr.append(element('td', dates.format(new Date(entry.occurred_at))), element('td', eventNames[entry.event]),
        element('td', entry.tracking_id), lines, element('td', receipt(entry.order_id) || '—'),
        element('td', entry.order_id ? money.format(entry.amount_fen / 100) : '—'));
      fragment.append(tr);
    }
    tbody.replaceChildren(fragment);
    report.querySelector('[data-table]').hidden = !rows.length;
    report.querySelector('[data-tally]').textContent = rows.length
      ? (rows.length > 100 ? '显示最近 100 条，共 ' + rows.length + ' 条。导出包含当前来源的全部记录。' : '共 ' + rows.length + ' 条记录')
      : '暂无记录。通过带有广告来源的商品链接浏览、加购或提交订单后，可在这里查看。';
  }

  async function makeLink(event) {
    event.preventDefault();
    const form = event.currentTarget;
    const input = form.elements.sku;
    const sku = Number(input.value.trim());
    let inCatalog;
    try {
      inCatalog = window.CoastfieldData ? await window.CoastfieldData.hasProduct(sku) :
        window.COASTFIELD_CATALOG?.some(p => p.id === sku);
    } catch {
      input.setCustomValidity('商品目录暂时无法读取，请重新生成链接');
      input.reportValidity();
      return;
    }
    if (!inCatalog) {
      input.setCustomValidity('目录中没有这个商品编号');
      input.reportValidity();
      return;
    }
    const manualRef = form.elements.ref.value.trim();
    if (manualRef && !uuid.test(manualRef)) {
      form.elements.ref.setCustomValidity('请输入完整的 UUID，或留空生成广告来源');
      form.elements.ref.reportValidity();
      return;
    }
    const ref = manualRef || uid();
    const path = 'index.html#/?product=' + sku + '&ref=' + ref;
    const link = report.querySelector('[data-generated]');
    link.href = path;
    link.textContent = path;
    link.hidden = false;
    form.elements.ref.value = ref;
  }

  function openReport() {
    if (report) {
      showRecords();
      return;
    }
    report = element('section');
    report.id = 'offline-ad-report';
    report.setAttribute('aria-labelledby', 'offline-ad-title');
    report.innerHTML = `
      <style>
      body:has(#offline-ad-report)>:not(#offline-ad-report){display:none!important}
      #offline-ad-report{min-height:100vh;background:#f6f6f2;color:#182924;padding:clamp(1.25rem,5vw,5rem);font:400 15px/1.6 var(--sans)}
      #offline-ad-report .report-inner{max-width:1180px;margin:0 auto}
      #offline-ad-report header,#offline-ad-report .tools,#offline-ad-report form{display:flex;flex-wrap:wrap;align-items:center;justify-content:space-between;gap:12px}
      #offline-ad-report h1{font:520 clamp(28px,4vw,46px)/1.2 var(--sans);margin:32px 0 12px}
      #offline-ad-report h2{font:520 20px/1.4 var(--sans);margin:0}
      #offline-ad-report p{margin:8px 0 16px;color:#46564f}
      #offline-ad-report a{color:#135d4b;text-decoration:underline}
      #offline-ad-report [hidden]{display:none!important}
      #offline-ad-report dl{display:grid;grid-template-columns:repeat(auto-fit,minmax(min(100%,135px),1fr));gap:1px;margin:24px 0;background:#d2dbd3;border:1px solid #d2dbd3}
      #offline-ad-report dl div{padding:18px;background:#fff}
      #offline-ad-report dt{color:#506059}#offline-ad-report dd{margin:5px 0 0;font-weight:650;font-size:clamp(20px,3.4vw,33px);overflow-wrap:anywhere}
      #offline-ad-report .scroller{max-width:100%;overflow:auto}
      #offline-ad-report table{font-size:13px;border-collapse:collapse;width:100%;min-width:800px}
      #offline-ad-report th,#offline-ad-report td{padding:10px 12px;border-bottom:1px solid #d1d8d1;text-align:left;vertical-align:top}
      #offline-ad-report th{background:#e6ebe4;white-space:nowrap}
      #offline-ad-report td:nth-child(3){overflow-wrap:anywhere;min-width:110px;max-width:170px;font-family:ui-monospace,monospace}
      #offline-ad-report td:last-child{white-space:nowrap}
      #offline-ad-report select,#offline-ad-report input,#offline-ad-report button{font:inherit;border:1px solid #adb9b0;border-radius:5px;padding:8px 10px;background:white;color:inherit;max-width:100%;height:auto}
      #offline-ad-report button{background:#173f33;color:#fff;border-color:#173f33;cursor:pointer}
      #offline-ad-report button:disabled{opacity:.45;cursor:default}
      #offline-ad-report .tools{justify-content:flex-start;margin:12px 0}
      #offline-ad-report details{margin:25px 0;padding:14px 0;border-top:1px solid #d1d8d1}
      #offline-ad-report summary{cursor:pointer;font-weight:600}
      #offline-ad-report form{justify-content:flex-start;margin-top:14px;align-items:end}
      #offline-ad-report form label{display:grid;gap:3px}#offline-ad-report [data-generated]{display:block;overflow-wrap:anywhere;margin-top:12px}
      </style>
      <div class="report-inner"><header><strong>有点东西</strong><a href="#/">返回商城</a></header>
        <h1 id="offline-ad-title" tabindex="-1">广告记录</h1>
        <p>记录保存在当前浏览器。订单按商品加入购物袋时的广告来源归因，金额仅包含该来源的商品。</p>
        <p role="status" data-status hidden>浏览器未能完整读写本机记录。请检查浏览器的存储权限和剩余空间。</p>
        <div class="tools"><label>广告来源 <select aria-label="广告来源"></select></label><button type="button" data-export>导出 CSV</button></div>
        <dl><div><dt>商品浏览次数</dt><dd></dd></div><div><dt>加购次数</dt><dd></dd></div>
          <div><dt>提交订单数</dt><dd></dd></div><div><dt>归因提交金额</dt><dd></dd></div>
          <div><dt>前往品牌官网的广告来源数</dt><dd></dd></div></dl>
        <h2>事件明细</h2><p data-tally></p>
        <div class="scroller" data-table><table><thead><tr><th>本地时间</th><th>事件</th><th>广告来源</th>
          <th>商品与数量</th><th>订单号</th><th>归因提交金额</th></tr></thead><tbody></tbody></table></div>
        <details><summary>生成带广告来源的商品链接</summary><p>相对链接从解压后的商城文件夹打开。</p>
          <form><label>商品编号<input name="sku" inputmode="numeric" required pattern="[0-9]+" placeholder="见商品网址中的 product"></label>
          <label>广告来源 UUID<input name="ref" placeholder="留空自动生成" autocomplete="off"></label><button>生成链接</button></form>
          <a data-generated hidden></a></details>
      </div>`;
    document.body.append(report);
    report.querySelector('[data-export]').addEventListener('click', exportFile);
    report.querySelector('select').addEventListener('change', e => { source = e.target.value; showRecords(); });
    report.querySelector('form').addEventListener('submit', makeLink);
    report.querySelector('form').addEventListener('input', e => {
      e.target.setCustomValidity('');
      report.querySelector('[data-generated]').hidden = true;
    });
    showRecords();
    report.querySelector('h1').focus();
  }

  function syncRoute() {
    if (location.hash === '#analytics') openReport();
    else {
      report?.remove();
      report = null;
    }
  }

  window.OfflineShopEvents = { snapshot, record };
  window.addEventListener('storage', e => {
    if (!e.key || e.key.startsWith(prefix)) queueRefresh();
  });
  window.addEventListener('hashchange', syncRoute);
  window.addEventListener('pageshow', syncRoute);
  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', syncRoute, { once: true });
  else syncRoute();
})();
