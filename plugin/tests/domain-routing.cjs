const assert = require("node:assert/strict");

// Test pages are fulfilled inside the browser. Their origin, extension registration,
// background worker and package are real. Only the conversation and catalog API are fixtures.
async function verifyDomainRouting(browser, worker, requests) {
  const question = "帮我选一台便携笔记本。";
  const answer = "可以按通勤重量和屏幕尺寸选择。";
  const pair = (prompt, reply) => `<!doctype html><main>${prompt.replace("PROMPT", question)}${reply.replace("REPLY", answer)}</main>`;
  const cases = [
    ["workbuddy", [
      "www.workbuddy.cn/app", "workbuddy.cn/app?from=test", "www.workbuddy.cn/app/task/example",
      "www.workbuddy.ai/app#/task/example", "workbuddy.ai/agents/", "www.codebuddy.cn/agents/test",
      "www.codebuddy.ai/agents/",
    ], '<div class="cr-self-bubble">PROMPT</div>', '<div data-assistant-copy-root><div data-markdown-content>REPLY</div></div>'],
    ["wenxiaobai", ["www.wenxiaobai.com/share/chat/test", "wenxiaobai.com/chat/test"],
      '<pre class="AllPutQuestionPure_question_content_pre__test">PROMPT</pre>',
      '<div class="Answser_answer_container__test"><div class="Answser_answer_content__test"><div class="markdown-body">REPLY</div></div></div>'],
    ["wenxiaobai", ["pro.wenxiaobai.com/"], '<chat-message-user><div class="chat-content-pure-text">PROMPT</div></chat-message-user>',
      '<chat-message-assistant><ai-chat-block-message><chat-content-rich-text><p>REPLY</p></chat-content-rich-text></ai-chat-block-message></chat-message-assistant>'],
    ["nami", ["bot.n.cn/chat/test"], '<div class="js-message-item"><div class="whitespace-pre-line break-all">PROMPT</div>',
      '<section class="message-item-section"><div class="markdown-container">REPLY</div></section></div>'],
    ["so_search", ["ai.so.com/"], '<div class="asd-w-chat-item question">PROMPT</div>',
      '<div class="ai-so-message-render"><div class="ai-so-message-render__cont"><div class="aibox-markdown">REPLY</div></div></div>'],
    ["dola", ["dola.com/chat/", "www.dola.com/chat/", "cici.com/chat/", "www.cici.com/chat/", "ciciai.com/chat/", "www.ciciai.com/chat/"],
      '<div class="bg-g-send-msg-bubble-bg"><div data-testid="message_text_content">PROMPT</div></div>',
      '<div data-testid="message_text_content" data-message-annotation-block-id="reply">REPLY</div>'],
    ["google_ai_studio", ["aistudio.google.com/prompts/test"], '<ms-chat-turn><div class="user-prompt-container">PROMPT</div></ms-chat-turn>',
      '<ms-chat-turn><div class="model-prompt-container">REPLY</div></ms-chat-turn>'],
    ["wenxin", ["wenxin.baidu.com/"], '<div class="cs-question-bubble"><div class="cs-question-pure-text">PROMPT</div></div>',
      '<div class="cs-answer-container"><div class="marklang">REPLY</div></div>'],
    ["minimax", ["agent.minimax.cn/", "agent.minimaxi.com/"], '<div class="message-container-user-text">PROMPT</div>',
      '<div class="mavis-assistant-reading-row"><div class="desktop-text-chat-body">REPLY</div></div>'],
    ["chatglm", ["www.chatglm.cn/"], '<div class="chat-list__message-row" data-message-role="user"><div class="chat-list__message-main">PROMPT</div></div>',
      '<div class="chat-list__message-row" data-message-role="assistant"><div class="markdown-body">REPLY</div></div>'],
    ["tiangong", ["skywork.ai/project/test", "www.skywork.ai/project/test"],
      '<li data-ui="chat.user-card"><p data-ui="chat.message.user.content">PROMPT</p></li>',
      '<li data-ui="chat.assistant-card"><div data-ui="chat.message.assistant"><div data-ui="chat.message.assistant.markdown">REPLY</div></div></li>'],
    ["yuanbao", ["yb.tencent.com/s/test-share"],
      '<div>反馈</div><div class="agent-chat__list__item--human agent-chat__list__item--toolbar-show" data-conv-id="q"><div class="agent-chat__bubble__content">PROMPT</div><div class="agent-chat__toolbar">复制</div></div>',
      '<div class="agent-chat__list__item--ai" data-conv-id="r"><div class="agent-chat__bubble__content"><div class="hyc-component-reasoner"><div class="hyc-component-reasoner__think"><div class="hyc-content-md-done"><div class="hyc-common-markdown-style">正在分析需求</div></div></div><div class="hyc-component-reasoner__text"><div class="hyc-content-md-done"><div class="hyc-common-markdown-style">REPLY</div></div></div></div></div></div>'],
    ["tongyi", ["tongyi.com/", "www.tongyi.com/"], '<div class="qwen-chat-message-user">PROMPT</div>',
      '<div class="qwen-chat-message-assistant"><div class="response-message-content">REPLY</div></div>'],
    ["chatgpt", ["chat.openai.com/"], '<div data-message-author-role="user">PROMPT</div>',
      '<div data-message-author-role="assistant"><div class="markdown">REPLY</div></div>'],
    ["chatgpt", ["chatgpt.com/share/test-share"],
      '<ol data-conversation-transcript><li data-message-role="user"><p data-user-message-copy>PROMPT</p></li>',
      '<li data-message-role="assistant"><div data-assistant-markdown-root><p>REPLY</p></div></li></ol>'],
  ];
  const checks = cases.flatMap(([platform, urls, prompt, reply]) => urls.map(url => ({
    platform, url: 'https://' + url, html: pair(prompt, reply),
  })));
  for (let i = 0; i < checks.length; i += 4) {
    await Promise.all(checks.slice(i, i + 4).map(async ({platform, url, html}) => {
      const page = await browser.newPage();
      try {
        await page.route("https://**/*", route => route.fulfill({contentType: "text/html; charset=utf-8", body: html}));
        await page.goto(url);
        await page.locator(".ai-ad-inline").waitFor({timeout: 10000});
        assert.equal(await page.locator(".ai-ad-inline").count(), 1, url);
        if (platform === "yuanbao") {
          assert.equal(await page.locator(".hyc-component-reasoner__think .ai-ad-inline").count(), 0);
        }
        assert.deepEqual(requests.filter(r => r.data?.url === url && r.path === "/api/match-ad")
          .map(r => [r.data.platform, r.data.message, r.data.ai_content]), [[platform, question, answer]], url);
      } finally { await page.close(); }
    }));
  }
  for (const url of ["https://www.workbuddy.cn/docs/overview", "https://www.workbuddy.cn/application",
    "https://www.codebuddy.cn/app", "https://www.workbuddy.cn.example.org/app", "https://yb.tencent.com/settings"]) {
    const page = await browser.newPage();
    try {
      await page.route("https://**/*", route => route.fulfill({contentType: "text/html", body: checks[0].html}));
      await page.goto(url);
      const state = await worker.evaluate(async url => {
        const tab = (await chrome.tabs.query({})).find(tab => tab.url === url);
        return [isSupportedTab(url), tab ? await pageStatus(tab.id) : null];
      }, url);
      assert.deepEqual(state, [false, null], url);
    } finally { await page.close(); }
  }
}
module.exports = { verifyDomainRouting };
