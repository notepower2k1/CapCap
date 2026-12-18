const { test } = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const { JSDOM } = require('jsdom');

function load(html) {
  const dom = new JSDOM(html, { url: 'https://chatgpt.com/', runScripts: 'outside-only' });
  let listener;
  dom.window.chrome = { runtime: { onMessage: { addListener(fn) { listener = fn; } } } };
  const source = fs.readFileSync(path.join(__dirname, '../content.js'), 'utf8');
  dom.window.eval(source.replace(/\}\)\(\);\s*$/, 'window.bridgeTest = { ChatGPT, Gemini, waitForReplyComplete, startFreshChat }; })();'));
  return { dom, chat: dom.window.bridgeTest.ChatGPT, gemini: dom.window.bridgeTest.Gemini,
    send: request => new Promise(resolve => listener(request, {}, resolve)),
    waitForReplyComplete: dom.window.bridgeTest.waitForReplyComplete, startFreshChat: dom.window.bridgeTest.startFreshChat };
}

test('latest agent turn is read even when older messages have role attributes', () => {
  const { dom, chat } = load(`
    <article data-testid="conversation-turn-1"><div data-message-author-role="assistant"><div class="markdown">Old rules</div></div></article>
    <article data-turn="user">Translate these lines</article>
    <div class="agent-turn"><div class="markdown"></div><div class="markdown"><ol><li>Xin chào</li><li>Tạm biệt</li></ol></div><button>Copy</button></div>
  `);
  try {
    const messages = chat.getAssistantMessages();
    assert.equal(messages.length, 2);
    assert.equal(chat.getAssistantText(messages.at(-1)), '1. Xin chào\n2. Tạm biệt');
  } finally { dom.window.close(); }
});

test('all markdown blocks are retained without duplicating nested prose', () => {
  const { dom, chat } = load(`<article data-turn="assistant"><div class="prose"><div class="markdown"><p>Character A</p></div></div><div class="markdown"><p>A calls B anh.</p></div></article>`);
  try {
    const text = chat.getAssistantText(chat.getAssistantMessages()[0]);
    assert.equal(text, 'Character A\n\nA calls B anh.');
  } finally { dom.window.close(); }
});

test('ChatGPT reads structured JSON from code without surrounding prose, headers or line numbers', () => {
  const { dom, chat } = load(`
    <article data-turn="assistant"><div data-dil-response>
      <p>Here is the recap.</p>
      <pre><code>{"example":true}</code></pre>
      <div data-d-component="code-block"><div>JSON <button>Copy code</button></div>
        <pre><code><div><span data-line-number>1</span>{</div>
          <div><span data-line-number>2</span>"segments":[{"narration":"Line {1}","cue_ids":[2]}]</div>
          <div><span data-line-number>3</span>}</div></code></pre>
      </div><p>Done.</p>
    </div></article>
  `);
  try {
    const node = chat.latestReply();
    assert.deepEqual(JSON.parse(chat.getAssistantText(node, 'segments')),
      { segments: [{ narration: 'Line {1}', cue_ids: [2] }] });
    assert.match(chat.getAssistantText(node), /Here is the recap/);
  } finally { dom.window.close(); }
});

test('Gemini reads structured JSON from a code block in the latest turn', () => {
  const { dom, gemini } = load('<model-response><p>Result:</p><pre><code>{"hooks":["a","b","c"]}</code></pre></model-response>');
  try {
    assert.equal(gemini.getResponseText(gemini.latestReply(), 'hooks'), '{"hooks":["a","b","c"]}');
  } finally { dom.window.close(); }
});

test('reads the DIL renderer observed on the live ChatGPT tab', () => {
  const { dom, chat } = load(`
    <div data-markdown-text-style="user-message">Analyze the dialogue</div>
    <div data-markdown-text-style="assistant-message">
      <div data-dil-source-message-id="response-1" data-markdown-copy="contents">
        <div data-dil-response data-dil-message-id="response-1">
          <h3 data-d-component="title"><span data-d-stream-run>Hồ sơ nhân vật</span></h3>
          <p data-d-component="text"><span data-d-stream-run>A gọi B là anh.</span></p>
        </div>
      </div>
    </div>
    <div data-markdown-text-style="assistant-message"><div data-dil-response>
      <ol start="1"><li><p>Xin chào.</p></li><li><p>Tạm biệt.</p></li></ol>
    </div></div>
  `);
  try {
    const messages = chat.getAssistantMessages();
    assert.equal(messages.length, 2);
    assert.equal(chat.getAssistantText(messages[0]), 'Hồ sơ nhân vật\n\nA gọi B là anh.');
    assert.equal(chat.getAssistantText(messages[1]), '1. Xin chào.\n2. Tạm biệt.');
  } finally { dom.window.close(); }
});

test('ChatGPT finds completion controls outside the DIL message selection wrapper', () => {
  const { dom, chat } = load(`<main><div data-markdown-text-style="user-message">Translate</div>
    <section><div data-chatgpt-selection-message-id="reply-1"><div data-markdown-text-style="assistant-message">
    <div data-dil-response>1. Hello</div></div></div><div><button aria-label="Copy response"></button></div></section></main>`);
  try {
    visible(dom.window.document.querySelector('button'));
    assert.equal(chat.isReplyComplete(), true);
    const reply = dom.window.document.querySelector('[data-dil-response]');
    visible(reply);
    reply.setAttribute('data-is-streaming', 'true');
    assert.equal(chat.isReplyComplete(), false);
    reply.removeAttribute('data-is-streaming');
    const container = reply.closest('section');
    container.parentElement.setAttribute('data-talvt-turn-state', 'in_progress');
    assert.equal(chat.isReplyComplete(), false);
    container.parentElement.setAttribute('data-talvt-turn-state', 'completed');
    assert.equal(chat.isReplyComplete(), true);
  } finally { dom.window.close(); }
});

test('Gemini recognizes the stop-generation label observed in Vietnamese UI', () => {
  const { dom, gemini } = load('<button aria-label="Ngừng tạo câu trả lời"></button>');
  try {
    visible(dom.window.document.querySelector('button'));
    assert.equal(gemini.isGenerating(), true);
  } finally { dom.window.close(); }
});

test('Gemini enables the localized temporary chat control and verifies it', async () => {
  const { dom, gemini } = load('<button aria-label="Cuộc trò chuyện tạm thời" aria-pressed="false"></button><main></main>');
  try {
    const button = dom.window.document.querySelector('button');
    Object.defineProperty(button, 'offsetWidth', { value: 20 });
    let clicks = 0;
    button.addEventListener('click', () => { clicks++; button.setAttribute('aria-pressed', 'true'); });
    assert.equal(gemini.isTemporaryChat(), false);
    await gemini.ensureTemporaryChat();
    await gemini.ensureTemporaryChat();
    assert.equal(clicks, 1);
  } finally { dom.window.close(); }
});

test('Gemini does not treat a sidebar entry as an active temporary chat', () => {
  const { dom, gemini } = load('<aside><button aria-label="Temporary chat"><i data-mat-icon-name="gemini_chat_temp"></i></button></aside><main>Normal chat</main>');
  try { assert.equal(gemini.isTemporaryChat(), false); }
  finally { dom.window.close(); }
});

test('Gemini recognizes the active state observed in the live DOM', async () => {
  const { dom, gemini } = load('<main><chat-window class="is-temporary-chat"></chat-window><gem-icon-button class="temp-chat-button temp-chat-on"><button aria-label="Cuộc trò chuyện tạm thời"></button></gem-icon-button></main>');
  try { await gemini.ensureTemporaryChat(); }
  finally { dom.window.close(); }
});

test('Gemini entry icon inside main does not falsely confirm temporary mode', () => {
  const { dom, gemini } = load('<main><chat-window></chat-window><gem-icon-button class="temp-chat-button"><button aria-label="Cuộc trò chuyện tạm thời"><mat-icon data-mat-icon-name="gemini_chat_temp"></mat-icon></button></gem-icon-button></main>');
  try { assert.equal(gemini.isTemporaryChat(), false); }
  finally { dom.window.close(); }
});

test('Gemini switches real active-state classes on before the first prompt', async () => {
  const { dom, gemini } = load('<main><chat-window></chat-window><gem-icon-button class="temp-chat-button"><button aria-label="Cuộc trò chuyện tạm thời"><mat-icon data-mat-icon-name="gemini_chat_temp"></mat-icon></button></gem-icon-button></main>');
  try {
    const button = dom.window.document.querySelector('button');
    Object.defineProperty(button, 'offsetWidth', { value: 20 });
    button.addEventListener('click', () => {
      dom.window.document.querySelector('chat-window').classList.add('is-temporary-chat');
      button.parentElement.classList.add('temp-chat-on');
    });
    await gemini.ensureTemporaryChat();
    assert.equal(gemini.isTemporaryChat(), true);
  } finally { dom.window.close(); }
});

test('Gemini keeps the same temporary conversation through six batches', async () => {
  const { dom, gemini } = load('<main><chat-window class="is-temporary-chat"><h1 class="temporary-chat-card-container">Temporary chat</h1></chat-window><gem-icon-button class="temp-chat-button temp-chat-on"><button aria-label="Cuộc trò chuyện tạm thời"></button></gem-icon-button></main>');
  try {
    let clicks = 0;
    dom.window.document.querySelector('button').addEventListener('click', () => { clicks++; });
    for (let batch = 0; batch < 6; batch++) {
      await gemini.ensureTemporaryChat();
      const chat = dom.window.document.querySelector('chat-window');
      chat.innerHTML = '<model-response>Batch ' + (batch + 1) + ' finished</model-response>';
    }
    assert.equal(clicks, 0);
  } finally { dom.window.close(); }
});

test('Gemini refuses to send if temporary mode cannot be verified', async () => {
  const { dom, gemini } = load('<main><div contenteditable="true">Existing draft</div></main>');
  try {
    const original = gemini.ensureTemporaryChat.bind(gemini);
    gemini.ensureTemporaryChat = () => original(1);
    await assert.rejects(gemini.typeAndSend('Private prompt', 'gemini', true), /No prompt was sent/);
    assert.equal(dom.window.document.querySelector('[contenteditable]').textContent, 'Existing draft');
  } finally { dom.window.close(); }
});

function visible(button) {
  Object.defineProperty(button, 'offsetWidth', { value: 20 });
}

for (const platform of ['chatgpt', 'gemini']) {
  test(`${platform}: old answer actions cannot finish the current streaming answer`, () => {
    const old = platform === 'chatgpt'
      ? '<article data-turn="assistant"><div data-markdown-text-style="assistant-message">Old</div><button aria-label="Copy response"></button></article>'
      : '<model-response><message-content>Old</message-content><button aria-label="Copy response"></button></model-response>';
    const current = platform === 'chatgpt'
      ? '<article data-turn="assistant" id="current"><div data-markdown-text-style="assistant-message">Partial</div><button hidden aria-label="Copy response"></button></article>'
      : '<model-response id="current"><message-content>Partial</message-content><button hidden aria-label="Copy response"></button></model-response>';
    const { dom, chat, gemini } = load(old + current);
    const api = platform === 'chatgpt' ? chat : gemini;
    try {
      const turn = dom.window.document.querySelector('#current');
      dom.window.document.querySelectorAll('button').forEach(visible);
      assert.equal(api.isReplyComplete(), false);
      turn.querySelector('button').hidden = false;
      turn.setAttribute('aria-busy', 'true');
      assert.equal(api.isReplyComplete(), false);
      turn.setAttribute('aria-busy', 'false');
      assert.equal(api.isReplyComplete(), true);
    } finally { dom.window.close(); }
  });
}

test('ChatGPT confirms submission through the new user-message DOM', async () => {
  const { dom, chat } = load('<form><div id="prompt-textarea" contenteditable="true">Prompt</div><button id="composer-submit-button"></button></form>');
  try {
    const button = dom.window.document.querySelector('button');
    visible(button);
    button.addEventListener('click', event => {
      event.preventDefault();
      const user = dom.window.document.createElement('div');
      user.setAttribute('data-markdown-text-style', 'user-message');
      user.textContent = 'Prompt';
      dom.window.document.body.append(user);
    });
    await chat.submitPrompt(dom.window.document.querySelector('#prompt-textarea'));
  } finally { dom.window.close(); }
});

test('Gemini reads all content from the latest response turn, not a nested last block', () => {
  const { dom, gemini } = load('<model-response><message-content><p>Old</p></message-content></model-response><model-response><message-content><p>1. First</p></message-content><message-content><p>2. Second</p></message-content></model-response>');
  try {
    assert.equal(gemini.getResponses().length, 2);
    assert.equal(gemini.getResponseText(gemini.latestReply()), '1. First\n\n2. Second');
  } finally { dom.window.close(); }
});

for (const platform of ['chatgpt', 'gemini']) {
  test(`${platform}: DOM completion attributes finish the wait without a stability delay`, async () => {
    const html = platform === 'chatgpt'
      ? '<article data-turn="assistant" aria-busy="true"><div data-markdown-text-style="assistant-message"><p>1. Answer</p></div><button hidden aria-label="Copy response"></button></article>'
      : '<model-response aria-busy="true"><message-content><p>1. Answer</p></message-content><button hidden aria-label="Copy response"></button></model-response>';
    const { dom, chat, gemini, waitForReplyComplete } = load(html);
    const api = platform === 'chatgpt' ? chat : gemini;
    try {
      const turn = dom.window.document.querySelector('[aria-busy]');
      const button = turn.querySelector('button');
      visible(button);
      let settled = false;
      const result = waitForReplyComplete({
        getCount: () => 1, initialCount: 0,
        getLatestNode: () => api.latestReply(),
        getLatestText: () => platform === 'chatgpt'
          ? chat.getAssistantText(api.latestReply()) : gemini.getResponseText(api.latestReply()),
        isComplete: () => api.isReplyComplete(), isGenerating: () => api.isGenerating()
      });
      result.then(() => { settled = true; });
      button.hidden = false;
      await new Promise(resolve => dom.window.queueMicrotask(resolve));
      assert.equal(settled, false);
      turn.setAttribute('aria-busy', 'false');
      // Only flush DOM mutation observers/microtasks, without advancing a timer.
      await new Promise(resolve => dom.window.queueMicrotask(resolve));
      assert.equal(await result, '1. Answer');
    } finally { dom.window.close(); }
  });
}

for (const platform of ['chatgpt', 'gemini']) {
  test(`${platform}: fresh-chat setup clears the old conversation before accepting a new batch`, async () => {
    const old = platform === 'chatgpt'
      ? '<div data-markdown-text-style="user-message">Old prompt</div><div data-markdown-text-style="assistant-message">Old reply</div>'
      : '<user-query>Old prompt</user-query><model-response>Old reply</model-response>';
    const composer = platform === 'chatgpt' ? '<div id="prompt-textarea" contenteditable="true"></div>' : '<rich-textarea><div class="ql-editor" contenteditable="true"></div></rich-textarea>';
    const { dom, startFreshChat } = load(`<main>${old}</main><button aria-label="New chat"></button>${composer}`);
    try {
      if (platform === 'chatgpt') dom.window.history.replaceState({}, '', '/?temporary-chat=true');
      dom.window.document.querySelectorAll('button, [contenteditable]').forEach(visible);
      dom.window.document.querySelector('button').addEventListener('click', () => {
        dom.window.document.querySelector('main').innerHTML = platform === 'gemini' ? '<chat-window class="is-temporary-chat"></chat-window>' : '';
      });
      await startFreshChat(platform, true);
      assert.equal(dom.window.document.querySelector('main').textContent, '');
    } finally { dom.window.close(); }
  });
}

test('fresh-chat setup refuses an unchanged old conversation', async () => {
  const { dom, startFreshChat } = load('<main><div data-markdown-text-style="assistant-message">Old answer</div></main><button aria-label="New chat"></button><div id="prompt-textarea" contenteditable="true"></div>');
  try {
    dom.window.document.querySelectorAll('button, [contenteditable]').forEach(visible);
    let now = 0;
    dom.window.Date.now = () => (now += 1000);
    dom.window.setTimeout = fn => { queueMicrotask(fn); return 1; };
    await assert.rejects(startFreshChat('chatgpt', false), /Cannot verify empty chat/);
  } finally { dom.window.close(); }
});

function translationHarness(platform) {
  const env = load('<main></main>');
  env.dom.reconfigure({ url: platform === 'chatgpt'
    ? 'https://chatgpt.com/?temporary-chat=true' : 'https://gemini.google.com/app' });
  const api = platform === 'chatgpt' ? env.chat : env.gemini;
  const sent = [];
  api.latestReply = () => env.dom.window.document.querySelector('main').lastElementChild;
  api.isGenerating = () => false;
  api.isTemporaryChat = () => true;
  api.typeAndSend = async prompt => {
    sent.push(prompt);
    const node = env.dom.window.document.createElement('div');
    node.textContent = '1. Translation';
    env.dom.window.document.querySelector('main').appendChild(node);
    return node.textContent;
  };
  const request = (id, shared = 'Approved rules', session = 'worker-1') => ({
    action: 'CAPCAP_TRANSLATE', platform, session_id: session, task_id: id,
    temporary_chat: true, reuse_chat: true, shared_prompt: shared,
    batch_prompt: `Return exactly 1 numbered line\n1. ${id}`,
    prompt: `${shared}\n\nReturn exactly 1 numbered line\n1. ${id}`
  });
  const state = req => env.send({ ...req, action: 'CAPCAP_CHAT_STATE' });
  return { ...env, api, sent, request, state };
}

for (const platform of ['chatgpt', 'gemini']) {
  test(`${platform}: shortening sends approved context once and restores it after the conversation is lost`, async () => {
    const env = translationHarness(platform);
    try {
      const shared = 'Shorten without changing meaning.\n' + JSON.stringify({ approved_context: 'A addresses B as senior.' });
      const request = id => {
        const batch = JSON.stringify({ cues: [{ id, text: 'Long subtitle' }], response_schema: { rewrites: [] } });
        return { ...env.request(id, shared), operation: 'summary', json_reply_key: 'rewrites',
          batch_prompt: batch, prompt: `${shared}\n\n${batch}` };
      };
      const first = request('primary:0');
      const second = request('primary:20');
      await env.send(first);
      await env.send(second);
      assert.deepEqual(env.sent, [first.prompt, second.batch_prompt]);
      assert.equal(env.sent.filter(prompt => prompt.includes('approved_context')).length, 1);
      assert.match(env.sent[1], /primary:20/);
      assert.match(env.sent[1], /rewrites/);
      env.dom.window.document.querySelector('main').replaceChildren();
      const resumed = request('primary:40');
      await env.send(resumed);
      assert.equal(env.sent.at(-1), resumed.prompt);
      assert.match(env.sent.at(-1), /A addresses B as senior/);
    } finally { env.dom.window.close(); }
  });

  test(`${platform}: context additions are sent only when that window lacks a revision`, async () => {
    const env = translationHarness(platform);
    try {
      await env.send(env.request('first'));
      const second = { ...env.request('second'), context_updates: [{ version: 1, text: 'Address A as anh' }] };
      await env.send(second);
      assert.match(env.sent.at(-1), /Address A as anh/);
      await env.send({ ...second, task_id: 'third', batch_prompt: 'Third batch' });
      assert.equal(env.sent.at(-1), 'Third batch');
      await env.send({ ...second, task_id: 'fourth', context_updates: [
        { version: 1, text: 'Address A as anh' }, { version: 2, text: 'A is a senior' }
      ] });
      assert.match(env.sent.at(-1), /A is a senior/);
      assert.doesNotMatch(env.sent.at(-1), /Address A as anh/);
    } finally { env.dom.window.close(); }
  });

  test(`${platform}: shared instructions are sent once while each batch keeps its own contract`, async () => {
    const env = translationHarness(platform);
    try {
      const first = env.request('first');
      assert.equal((await env.state(first)).can_continue, false);
      assert.match((await env.send(first)).diagnostics, /prompt_mode=full/);
      const second = env.request('second');
      assert.equal((await env.state(second)).can_continue, true);
      const result = await env.send(second);
      assert.match(result.diagnostics, /prompt_mode=continuation/);
      assert.deepEqual(env.sent, [first.prompt, second.batch_prompt]);
      assert.equal(env.sent.filter(prompt => prompt.includes('Approved rules')).length, 1);
    } finally { env.dom.window.close(); }
  });

  test(`${platform}: changed rules, session or conversation always restores the full prompt`, async () => {
    const env = translationHarness(platform);
    try {
      await env.send(env.request('first'));
      const changed = env.request('changed', 'Corrected address rules');
      assert.equal((await env.state(changed)).can_continue, false);
      await env.send(changed);
      assert.equal(env.sent.at(-1), changed.prompt);
      const otherSession = env.request('other', 'Corrected address rules', 'worker-2');
      assert.equal((await env.state(otherSession)).can_continue, false);
      await env.send(otherSession);
      assert.equal(env.sent.at(-1), otherSession.prompt);
      env.dom.window.document.querySelector('main').replaceChildren();
      const afterReset = env.request('reset', 'Corrected address rules', 'worker-2');
      assert.equal((await env.state(afterReset)).can_continue, false);
      await env.send(afterReset);
      assert.equal(env.sent.at(-1), afterReset.prompt);
      const afterNavigation = env.request('navigation', 'Corrected address rules', 'worker-2');
      env.dom.reconfigure({ url: `${env.dom.window.location.href}#another-chat` });
      assert.equal((await env.state(afterNavigation)).can_continue, false);
    } finally { env.dom.window.close(); }
  });

  test(`${platform}: a failed reply or cancellation never leaves reusable instructions`, async () => {
    const env = translationHarness(platform);
    try {
      await env.send(env.request('first'));
      const succeed = env.api.typeAndSend;
      env.api.typeAndSend = async () => { throw Error('No response'); };
      assert.equal((await env.send(env.request('failed'))).success, false);
      assert.equal((await env.state(env.request('retry'))).can_continue, false);
      env.api.typeAndSend = succeed;
      const retry = env.request('retry');
      await env.send(retry);
      assert.equal(env.sent.at(-1), retry.prompt);
      assert.equal((await env.state({ ...retry, prompt_scope: 'new-run' })).can_continue, false);
      await env.send({ action: 'CAPCAP_ABORT' });
      assert.equal((await env.state(env.request('after-cancel'))).can_continue, false);
    } finally { env.dom.window.close(); }
  });
}

test('Shadow DOM banner mounts on CAPCAP_NEW_CHAT/CAPCAP_TRANSLATE without polluting document buttons or reply extraction', async () => {
  const env = translationHarness('chatgpt');
  try {
    const doc = env.dom.window.document;
    const composer = doc.createElement('div');
    composer.id = 'prompt-textarea';
    composer.setAttribute('contenteditable', 'true');
    Object.defineProperty(composer, 'offsetWidth', { value: 200 });
    doc.body.appendChild(composer);

    const buttonCountBefore = doc.querySelectorAll('button').length;
    const newChatRes = await env.send({ action: 'CAPCAP_NEW_CHAT', platform: 'chatgpt', temporary_chat: true });
    assert.equal(newChatRes.success, true);

    let banner = doc.getElementById('capcap-bridge-translation-note');
    assert.ok(banner, 'banner should mount on CAPCAP_NEW_CHAT');
    assert.equal(banner.parentElement, doc.documentElement);
    assert.equal(doc.body.contains(banner), false);
    assert.equal(banner.getAttribute('aria-hidden'), 'true');
    assert.ok(banner.shadowRoot);
    assert.match(banner.shadowRoot.textContent, /Giữ cửa sổ này hiển thị/);
    assert.equal(doc.querySelectorAll('button').length, buttonCountBefore);

    banner.remove();
    const translateRes = await env.send(env.request('banner-translate'));
    assert.equal(translateRes.success, true);
    assert.equal(translateRes.text, '1. Translation');
    banner = doc.getElementById('capcap-bridge-translation-note');
    assert.ok(banner, 'banner should mount on CAPCAP_TRANSLATE');
    assert.equal(banner.parentElement, doc.documentElement);
    assert.equal(doc.body.contains(banner), false);
    assert.equal(doc.querySelectorAll('button').length, buttonCountBefore);
  } finally { env.dom.window.close(); }
});

test('Shadow DOM banner close button dismisses and prevents re-showing on subsequent messages', async () => {
  const env = translationHarness('chatgpt');
  try {
    const doc = env.dom.window.document;
    const composer = doc.createElement('div');
    composer.id = 'prompt-textarea';
    composer.setAttribute('contenteditable', 'true');
    Object.defineProperty(composer, 'offsetWidth', { value: 200 });
    doc.body.appendChild(composer);

    await env.send(env.request('first'));
    const banner = doc.getElementById('capcap-bridge-translation-note');
    assert.ok(banner && banner.shadowRoot);
    const closeBtn = banner.shadowRoot.querySelector('button');
    assert.ok(closeBtn);
    closeBtn.click();

    assert.equal(doc.getElementById('capcap-bridge-translation-note'), null);
    await env.send(env.request('second'));
    assert.equal(doc.getElementById('capcap-bridge-translation-note'), null);
    await env.send({ action: 'CAPCAP_NEW_CHAT', platform: 'chatgpt', temporary_chat: true });
    assert.equal(doc.getElementById('capcap-bridge-translation-note'), null);
  } finally { env.dom.window.close(); }
});

test('CAPCAP_ABORT and CAPCAP_CLEANUP_CHAT remove the Shadow DOM banner when present', async () => {
  const env = translationHarness('chatgpt');
  try {
    const doc = env.dom.window.document;
    await env.send(env.request('first'));
    assert.ok(doc.getElementById('capcap-bridge-translation-note'));
    await env.send({ action: 'CAPCAP_ABORT' });
    assert.equal(doc.getElementById('capcap-bridge-translation-note'), null);

    await env.send(env.request('second'));
    assert.ok(doc.getElementById('capcap-bridge-translation-note'));
    const cleanupRes = await env.send({ action: 'CAPCAP_CLEANUP_CHAT' });
    assert.equal(cleanupRes.success, true);
    assert.equal(doc.getElementById('capcap-bridge-translation-note'), null);
  } finally { env.dom.window.close(); }
});

test('Gemini recognizes copy-button, mat-icon content_copy, and message-actions outside model-response without leaking from older turns', () => {
  const { dom, gemini } = load(`
    <div class="turn">
      <user-query>Old question</user-query>
      <model-response>Old reply</model-response>
      <message-actions><button>Old copy</button></message-actions>
    </div>
    <div class="turn">
      <user-query>New question</user-query>
      <div class="response-wrap">
        <model-response>New reply</model-response>
        <message-actions><button id="outside-btn"></button></message-actions>
      </div>
    </div>
  `);
  try {
    const doc = dom.window.document;
    doc.querySelectorAll('.turn:first-child button').forEach(visible);
    assert.equal(gemini.isReplyComplete(), false);

    const outsideBtn = doc.querySelector('#outside-btn');
    visible(outsideBtn);
    assert.equal(gemini.isReplyComplete(), true);
  } finally { dom.window.close(); }

  const copyBtnEnv = load('<model-response><message-content>Done</message-content><copy-button></copy-button></model-response>');
  try {
    visible(copyBtnEnv.dom.window.document.querySelector('copy-button'));
    assert.equal(copyBtnEnv.gemini.isReplyComplete(), true);
  } finally { copyBtnEnv.dom.window.close(); }

  const matIconEnv = load('<model-response><message-content>Done</message-content><button><mat-icon data-mat-icon-name="content_copy"></mat-icon></button></model-response>');
  try {
    visible(matIconEnv.dom.window.document.querySelector('mat-icon'));
    assert.equal(matIconEnv.gemini.isReplyComplete(), true);
  } finally { matIconEnv.dom.window.close(); }
});

test('Gemini ignores hidden [aria-busy="true"] children while visible ones block completion', () => {
  const { dom, gemini } = load(`
    <model-response>
      <message-content>1. Done</message-content>
      <div id="spinner" aria-busy="true" hidden></div>
      <copy-button></copy-button>
    </model-response>
  `);
  try {
    const doc = dom.window.document;
    visible(doc.querySelector('copy-button'));
    assert.equal(gemini.isReplyComplete(), true);
    const spinner = doc.querySelector('#spinner');
    spinner.hidden = false;
    visible(spinner);
    assert.equal(gemini.isReplyComplete(), false);
  } finally { dom.window.close(); }
});

test('waitForReplyComplete resolves via stable-text fallback when numbered cues match and completion UI is absent', async () => {
  const { dom, waitForReplyComplete } = load('<main><model-response><message-content>1. First\n2. Second</message-content></model-response></main>');
  try {
    const reply = dom.window.document.querySelector('model-response');
    const resultPromise = waitForReplyComplete({
      getCount: () => 1,
      initialCount: 0,
      getLatestNode: () => reply,
      getLatestText: () => '1. First\n2. Second',
      isComplete: () => false,
      isGenerating: () => false,
      isStreaming: () => false,
      expectedCues: 2,
      matchedFallbackMs: 10,
      stableFallbackMs: 15000,
      platformName: 'Google Gemini',
      platform: 'gemini'
    });
    await new Promise(resolve => setTimeout(resolve, 25));
    dom.window.document.body.classList.toggle('fallback-tick');
    assert.equal(await resultPromise, '1. First\n2. Second');
  } finally { dom.window.close(); }
});

test('CAPCAP_TRANSLATE emits CAPCAP_TASK_RESULT with task_id via chrome.runtime.sendMessage alongside sendResponse', async () => {
  const env = translationHarness('chatgpt');
  try {
    const runtimeMessages = [];
    env.dom.window.chrome.runtime.sendMessage = (msg) => {
      runtimeMessages.push(msg);
      return Promise.resolve();
    };
    const res = await env.send(env.request('backup-task-42'));
    assert.equal(res.success, true);
    assert.equal(res.text, '1. Translation');
    const backup = runtimeMessages.find(m => m.type === 'CAPCAP_TASK_RESULT');
    assert.ok(backup, 'expected CAPCAP_TASK_RESULT runtime message');
    assert.equal(backup.task_id, 'backup-task-42');
    assert.equal(backup.platform, 'chatgpt');
    assert.equal(backup.success, true);
    assert.equal(backup.text, '1. Translation');
  } finally { env.dom.window.close(); }
});

test('Gemini.getResponseText strips thoughts, chrome/footer, and visually-hidden prompt previews', () => {
  const { dom, gemini } = load(`
    <model-response>
      <model-thoughts><p>Thinking notes...</p></model-thoughts>
      <response-container-header>
        <div class="cdk-visually-hidden">Translate these Chinese (zh-Hans)->Vietnamese (vi) subtitles for a Short Drama / Douyin / Fast-Paced…</div>
      </response-container-header>
      <message-content>
        <ol><li>Cái chuyện này mà còn phải hỏi à?</li></ol>
        <span class="cdk-visually-hidden">Translate these Chinese (zh-Hans)->Vietnamese (vi) subtitles for a Short Drama / Douyin / Fast-Paced…</span>
      </message-content>
      <response-container-footer>
        <p>Footer notice</p>
        <div class="response-footer">Translate these Chinese (zh-Hans)->Vietnamese (vi) subtitles for a Short Drama / Douyin / Fast-Paced…</div>
      </response-container-footer>
    </model-response>
  `);
  try {
    const text = gemini.getResponseText(gemini.latestReply());
    assert.equal(text, '1. Cái chuyện này mà còn phải hỏi à?');
  } finally { dom.window.close(); }
});
