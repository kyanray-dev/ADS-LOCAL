// Digital orders use the same submission IDs as attribution. One immutable entry
// per order keeps concurrent tabs and interrupted checkout retries independent.
(() => {
  'use strict';
  const orderPrefix = 'coastfield.tools.order.';
  const resources = {
    'menu-week': ['一周菜单与采购清单', 'HTML', menuPlanner],
    'budget-ledger': ['家庭月度收支记账表', 'CSV', householdLedger],
    'travel-plan': ['旅行行程与预算表', 'CSV', travelPlan],
    'study-focus': ['番茄钟学习计划工具', 'HTML', focusTimer],
    'plant-calendar': ['植物浇水提醒日历生成工具', 'HTML', plantCalendar],
  };

  function deliver(storage, orderId, delivery) {
    if (!storage.getItem(orderPrefix + orderId)) {
      storage.setItem(orderPrefix + orderId, JSON.stringify(delivery));
    }
  }

  function library(storage) {
    const owned = new Set();
    for (let i = 0; i < storage.length; i++) {
      const key = storage.key(i);
      if (!key?.startsWith(orderPrefix)) continue;
      let entry;
      try { entry = JSON.parse(storage.getItem(key)); } catch { continue; }
      if (!entry || !Number.isFinite(entry.at) || !Array.isArray(entry.resources)) continue;
      for (const slug of entry.resources) if (Object.hasOwn(resources, slug)) owned.add(slug);
    }
    const available = Object.entries(resources)
      .filter(([key]) => owned.has(key))
      .map(([key, [title, format]]) => ({ key, title, format }));
    return { available };
  }

  function download(storage, key) {
    if (!library(storage).available.some(resource => resource.key === key)) return false;
    const [title, format, render] = resources[key];
    const type = format === 'CSV' ? 'text/csv;charset=utf-8' : 'text/html;charset=utf-8';
    const url = URL.createObjectURL(new Blob([render()], { type }));
    const link = document.createElement('a');
    link.href = url;
    link.download = title + '.' + format.toLowerCase();
    document.body.append(link);
    link.click();
    link.remove();
    setTimeout(() => URL.revokeObjectURL(url), 15000);
    return true;
  }

  function csv(rows) {
    const quote = value => '"' + String(value).replaceAll('"', '""') + '"';
    return '\uFEFF' + rows.map(row => row.map(quote).join(',')).join('\r\n') + '\r\n';
  }

  function householdLedger() {
    const rows = [['日期','类别','摘要','支付方式','收入（元）','支出（元）','累计净收支（元）']];
    for (let row = 2; row <= 32; row++) {
      rows.push(['','','','','','', '=SUM(E$2:E' + row + ')-SUM(F$2:F' + row + ')']);
    }
    rows.push(['','本月合计','','','=SUM(E2:E32)','=SUM(F2:F32)','=E33-F33']);
    return csv(rows);
  }

  function travelPlan() {
    const rows = [['日期','时间','地点与安排','交通或预订备注','类别','预算（元）','实付（元）','预算余量（元）']];
    for (let row = 2; row <= 25; row++) rows.push(['','','','','','','','=F' + row + '-G' + row]);
    rows.push(['','行程合计','','','','=SUM(F2:F25)','=SUM(G2:G25)','=F26-G26']);
    return csv(rows);
  }

  function page(title, body, start) {
    return '<!doctype html><html lang="zh-CN"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">' +
      '<title>' + title + ' · 有点东西</title><style>' +
      '*{box-sizing:border-box}body{background:#f7f6f0;color:#213b39;font:16px/1.5 system-ui,sans-serif;margin:0;padding:clamp(14px,5vw,64px)}' +
      'main{max-width:820px;margin:auto;background:white;padding:clamp(18px,4vw,48px);border:1px solid #c8d4cc}h1{font-size:clamp(25px,5vw,37px);line-height:1.2;margin:0 0 22px}h2{font-size:19px;margin:20px 0 6px}table{width:100%;border-collapse:collapse;table-layout:fixed}td,th{padding:9px;border:1px solid #bfcdc7;text-align:left;height:39px}th{background:#e8efea}button,input,textarea,select{font:inherit}label{display:block;margin:12px 0}' +
      'button{background:#224844;color:white;border:0;padding:9px 15px;margin:4px 5px 4px 0;cursor:pointer}input,textarea,select{padding:6px 8px;max-width:100%}textarea{display:block;width:100%;min-height:56px}output{display:block;margin:10px 0;font:600 clamp(44px,10vw,80px)/1.2 system-ui;font-variant-numeric:tabular-nums}.muted{color:#546861;font-size:14px}.menu td:first-child{font-weight:bold;background:#edf3ef}.menu th:first-child{width:16%}@page{size:A4;margin:15mm}@media print{body,main{padding:0;background:white;border:0}button,.screen{display:none!important}tr{break-inside:avoid}}' +
      '</style><main><h1>' + title + '</h1>' + body + '</main>' +
      (start ? '<script>(' + start.toString() + ')();<\/script>' : '') + '</html>';
  }

  function menuPlanner() {
    const cell = '<td contenteditable="true"></td>';
    const days = Array.from('一二三四五六日', d => '<tr><td>周' + d + '</td>' + cell.repeat(3) + '</tr>').join('');
    const groceries = ['果蔬','肉蛋豆奶','米面主食','调味杂货'].map(s => '<tr><th>' + s + '</th>' + cell + '</tr>').join('');
    return page('一周菜单与采购清单', '<p>起始日期 <span contenteditable="true">____年__月__日</span></p>' +
      '<table class="menu"><thead><tr><th>星期</th><th>早餐</th><th>午餐</th><th>晚餐</th></tr></thead><tbody>' + days + '</tbody></table>' +
      '<h2>采购清单</h2><table><colgroup><col style="width:24%"><col></colgroup>' + groceries + '</table>' +
      '<p class="screen muted">点击表格填写，完成后打印或保存为 PDF。</p><button onclick="print()">打印菜单</button>');
  }

  function focusTimer() {
    return page('番茄钟学习计划', '<label>当前任务<textarea placeholder="这一段专注想完成什么？"></textarea></label>' +
      '<label>时段 <select id="mode"><option value="25">专注 · 25 分钟</option><option value="5">短休 · 5 分钟</option><option value="15">长休 · 15 分钟</option></select></label>' +
      '<output id="clock">25:00</output><button id="start">开始</button><button id="reset">重置</button><p id="status" role="status"></p>', function () {
      const mode = document.querySelector('#mode'), clock = document.querySelector('#clock');
      const start = document.querySelector('#start'), status = document.querySelector('#status');
      let remaining = Number(mode.value) * 60000, end = 0, interval;
      function display() {
        if (end) remaining = Math.max(0, end - Date.now());
        const sec = Math.ceil(remaining / 1000);
        clock.textContent = String(Math.floor(sec / 60)).padStart(2,'0') + ':' + String(sec % 60).padStart(2,'0');
        document.title = clock.textContent + ' · ' + mode.selectedOptions[0].textContent;
        if (remaining === 0 && end) { clearInterval(interval); end = 0; start.textContent = '重新开始'; status.textContent = '这一段已完成'; }
      }
      function reset() { clearInterval(interval); end = 0; remaining = Number(mode.value) * 60000; start.textContent = '开始'; status.textContent=''; display(); }
      mode.onchange = reset;
      document.querySelector('#reset').onclick = reset;
      start.onclick = () => {
        if (end) { display(); clearInterval(interval); end = 0; start.textContent = '继续'; return; }
        if (!remaining) reset();
        end = Date.now() + remaining;
        interval = setInterval(display, 250);
        start.textContent = '暂停';
      };
    });
  }

  function plantCalendar() {
    return page('植物浇水提醒日历', '<form><label>植物名称 <input name="plant" required maxlength="20" placeholder="窗台薄荷"></label>' +
      '<label>首次提醒 <input type="datetime-local" name="first" required></label><label>间隔天数 <input name="days" type="number" min="1" max="365" value="7" required></label>' +
      '<button>导出 24 次提醒</button></form><p class="muted">将下载的 .ics 文件导入日历，提醒按当地时间显示。</p>', function () {
      const form = document.querySelector('form');
      const now = new Date();
      now.setMinutes(now.getMinutes() - now.getTimezoneOffset());
      form.elements.first.value = now.toISOString().slice(0,16);
      form.onsubmit = event => {
        event.preventDefault();
        const plant = form.elements.plant.value.trim();
        if (!plant) { form.elements.plant.focus(); return; }
        const start = form.elements.first.value.replace(/[-:]/g,'') + '00';
        const escaped = plant.replace(/\\/g,'\\\\').replace(/\r?\n/g,'\\n').replace(/[,;]/g,c=>'\\'+c);
        const stamp = new Date().toISOString().replace(/[-:]/g,'').replace(/\.\d{3}/,'');
        const lines = ['BEGIN:VCALENDAR','VERSION:2.0','PRODID:-//YouDianDongXi//Plant Care//ZH','BEGIN:VEVENT',
          'UID:'+Date.now()+'-'+Math.random().toString(36).slice(2)+'@shop.kyan.uno','DTSTAMP:'+stamp,'DTSTART:'+start,
          'RRULE:FREQ=DAILY;INTERVAL='+form.elements.days.value+';COUNT=24','SUMMARY:浇水 · '+escaped,'BEGIN:VALARM',
          'ACTION:DISPLAY','DESCRIPTION:植物浇水提醒','TRIGGER:PT0M','END:VALARM','END:VEVENT','END:VCALENDAR'];
        const enc = new TextEncoder();
        const folded = lines.map(line => {
          let current = '', bytes = 0, out = [];
          for (const char of line) {
            const count = enc.encode(char).length;
            if (bytes + count > 75) { out.push(current); current = ' '; bytes = 1; }
            current += char; bytes += count;
          }
          return [...out,current].join('\r\n');
        }).join('\r\n') + '\r\n';
        const url = URL.createObjectURL(new Blob([folded],{type:'text/calendar;charset=utf-8'}));
        const link = document.createElement('a');
        link.href = url; link.download = '植物浇水.ics'; document.body.append(link); link.click(); link.remove();
        setTimeout(()=>URL.revokeObjectURL(url),15000);
      };
    });
  }

  window.ShopServices = { deliver, library, download };
})();
