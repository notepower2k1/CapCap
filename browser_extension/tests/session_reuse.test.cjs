const { test } = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');

function setup({ holdReplies = false, queue = [], disconnectedFirstTab = false, failNewChat = false,
  failResultCount = 0,
  rereadText = '1. First\n2. Second', responseText = 'AI response',
  extensionConnected = true, serverReachable = true,
  lastFocusedBounds = { left: 0, top: 0, width: 1366, height: 768 } } = {}) {
  const tabs = new Map();
  const sentTo = [];
  const sentMessages = [];
  const chatStates = new Map();
  const updatedTabs = [];
  const closedWindows = [];
  const closedTabs = [];
  const windowStates = new Map();
  const windowUpdates = [];
  const createdWindowOptions = [];
  const replies = new Map();
  const results = [];
  const progressPosts = [];
  const aborted = [];
  const freshChats = [];
  const rereads = [];
  const stored = {};
  let remainingResultFailures = failResultCount;
  let messageListener;
  let created = 0;
  const event = () => ({ addListener() {}, removeListener() {} });
  const context = vm.createContext({
    URL, AbortController, console: { log() {}, warn() {}, error() {} },
    setTimeout(fn, ms) { if (ms <= 30000) queueMicrotask(fn); return 1; }, clearTimeout() {},
    setInterval: () => 1, clearInterval: () => {},
    fetch: async (url, options) => {
      if (url.endsWith('/progress')) {
        progressPosts.push(JSON.parse(options.body));
        return { ok: true, json: async () => ({ ok: true }) };
      }
      if (url.endsWith('/result')) {
        const body = JSON.parse(options.body);
        if (remainingResultFailures > 0) {
          remainingResultFailures--;
          return { ok: false, status: 500, json: async () => ({ ok: false }) };
        }
        results.push(body);
        return { ok: true, json: async () => ({ ok: true }) };
      }
      if (url.endsWith('/status')) {
        if (!serverReachable) throw Error('ECONNREFUSED');
        return { ok: true, json: async () => ({ ok: true, extension_connected: extensionConnected }) };
      }
      if (url.includes('/heartbeat')) {
        if (!serverReachable) throw Error('ECONNREFUSED');
        return { ok: true, json: async () => ({ ok: true }) };
      }
      if (!serverReachable) throw Error('ECONNREFUSED');
      return { ok: true, json: async () => {
        const task = queue.shift();
        return { has_task: !!task, task };
      } };
    },
    chrome: {
      storage: { local: {
        get: async () => ({ ...stored }),
        set: async data => Object.assign(stored, data)
      } },
      tabs: {
        onRemoved: event(),
        onUpdated: { addListener(fn) { queueMicrotask(() => fn(created, { status: 'complete' }, tabs.get(created))); }, removeListener() {} },
        get: async id => { if (!tabs.has(id)) throw Error('No tab'); return tabs.get(id); },
        query: async () => [...tabs.values()],
        update: async (id, changes) => {
          updatedTabs.push({ id, changes });
          Object.assign(tabs.get(id), changes);
          return tabs.get(id);
        },
        create: async ({ url }) => {
          const id = ++created;
          const tab = { id, windowId: 100, url, status: 'complete' };
          tabs.set(id, tab);
          return tab;
        },
        remove: async id => { closedTabs.push(id); tabs.delete(id); },
        sendMessage: async (id, message) => {
          if (message.action === 'CAPCAP_CHAT_STATE') {
            const state = chatStates.get(id);
            return { can_continue: !!state && state.session_id === message.session_id &&
              state.shared_prompt === message.shared_prompt && state.prompt_scope === message.prompt_scope };
          }
          if (message.action === 'CAPCAP_READ_REPLY') {
            rereads.push(message.task_id);
            return { success: true, text: rereadText };
          }
          if (message.action === 'CAPCAP_NEW_CHAT') {
            freshChats.push(id);
            chatStates.delete(id);
            return { success: !failNewChat, error: failNewChat ? 'Cannot verify fresh chat' : '' };
          }
          if (message.action === 'CAPCAP_ABORT') aborted.push(id);
          if (message.action === 'CAPCAP_TRANSLATE') {
            if (disconnectedFirstTab && id === 1) throw Error('Receiving end does not exist');
            sentTo.push(id);
            sentMessages.push(message);
            const result = holdReplies ? await new Promise(resolve => replies.set(id, resolve))
              : { success: true, text: responseText };
            if (result.success && message.reuse_chat) chatStates.set(id, message);
            return result;
          }
          return { success: true, text: 'AI response' };
        }
      },
      scripting: { executeScript: async options => {
        if (options.files) throw Error('Receiving end does not exist');
        return [{ result: { reply_chars: 30, alerts: [] } }];
      } },
      windows: {
        onRemoved: event(),
        getLastFocused: async () => lastFocusedBounds,
        get: async id => {
          if (!windowStates.has(id)) throw Error('No window');
          return { id, state: windowStates.get(id) || 'normal' };
        },
        update: async (id, changes) => {
          windowUpdates.push({ id, changes: JSON.parse(JSON.stringify(changes)) });
          if (!windowStates.has(id)) throw Error('No window');
          if (changes.state) windowStates.set(id, changes.state);
          return { id, state: windowStates.get(id) };
        },
        create: async (options) => {
          createdWindowOptions.push(options);
          const id = ++created;
          const tab = { id, windowId: id, url: options.url, status: 'complete' };
          tabs.set(id, tab);
          windowStates.set(id, 'normal');
          return { id, tabs: [tab] };
        },
        remove: async id => { closedWindows.push(id); tabs.delete(id); windowStates.delete(id); }
      },
      alarms: { create() {}, onAlarm: event() },
      runtime: { onInstalled: event(), onStartup: event(), onMessage: { addListener(fn) { messageListener = fn; } } }
    }
  });
  const source = fs.readFileSync(path.join(__dirname, '../background.js'), 'utf8');
  vm.runInContext(source.replace(/startPolling\(\);\s*$/, 'globalThis.bridgeTest = { handleTask, executeTask, pollCycle, activeTasks, handleCanceledIds, postResult };'), context);
  const task = (id, operation, platform = 'chatgpt') => context.bridgeTest.handleTask({
    id, type: 'translate', session_id: id, operation, platform, temporary_chat: true, prompt: 'Test'
  });
  return {
    task, tabs, sentTo, sentMessages, updatedTabs, closedWindows, closedTabs, windowStates, windowUpdates, createdWindowOptions,
    replies, results, progressPosts, aborted, stored, freshChats, rereads,
    created: () => created, ...context.bridgeTest,
    progress: id => messageListener({ type: 'CAPCAP_PROGRESS', phase: 'generating', chars: 42 }, { tab: { id } }, () => {}),
    sendRuntimeMessage: (msg) => new Promise((resolve) => {
      const done = (resp) => resolve(resp === undefined ? undefined : JSON.parse(JSON.stringify(resp)));
      const asyncResp = messageListener(msg, {}, done);
      if (asyncResp === false) done(undefined);
    })
  };
}

for (const platform of ['chatgpt', 'gemini']) {
  test(`${platform}: analysis, re-analysis and translation share one popup`, async () => {
    const env = setup();
    await env.task('analysis', 'context', platform);
    await env.task('review-again', 'context', platform);
    await env.task('translation', 'batch', platform);
    assert.equal(env.created(), 1);
    assert.deepEqual(env.sentTo, [1, 1, 1]);
    await env.handleTask({ id: 'cleanup', type: 'cleanup_session', session_id: 'translation', platform });
    assert.deepEqual(env.closedWindows, [1]);
  });
}

test('structured analysis re-reads the same turn once before a format retry', async () => {
  const rereadText = '{"segments":[{"narration":"Recap","cue_ids":[2]}]}';
  const env = setup({ rereadText });
  await env.executeTask({ id: 'recap', type: 'translate', session_id: 'recap-session',
    operation: 'summary', platform: 'chatgpt', json_reply_key: 'segments', prompt: 'Test' });
  assert.deepEqual(env.rereads, ['recap']);
  assert.equal(env.sentTo.length, 1);
  assert.equal(env.results[0].text, rereadText);
});

for (const platform of ['chatgpt', 'gemini']) {
  test(`${platform}: shortening keeps the temporary conversation when the chat URL changes`, async () => {
    const env = setup({ responseText: '{"rewrites":[{"id":"primary:0","text":"Short"}]}' });
    const task = { type: 'translate', session_id: 'shorten-session', operation: 'summary', platform,
      isolated: true, keep_open: true, temporary_chat: true, reuse_chat: true,
      shared_prompt: 'Shorten in the same language; preserve names and address rules.',
      batch_prompt: 'First batch', prompt_scope: 'shorten-scope', prompt: 'Full first prompt', json_reply_key: 'rewrites' };
    await env.executeTask({ ...task, id: 'shorten-1', new_chat: true });
    env.tabs.get(1).url = platform === 'chatgpt' ? 'https://chatgpt.com/c/temporary-thread' : 'https://gemini.google.com/app/temporary-thread';
    await env.executeTask({ ...task, id: 'shorten-2', new_chat: false, batch_prompt: 'Second batch' });
    assert.equal(env.created(), 1);
    assert.deepEqual(env.sentTo, [1, 1]);
    assert.equal(env.freshChats.length, 1);
    assert.ok(env.updatedTabs.every(update => !update.changes.url), 'must not refresh the page between shortening batches');
    assert.ok(env.results.every(result => result.success));
    assert.equal(env.closedWindows.length, 0);
    assert.equal(env.closedTabs.length, 0);
    await env.handleTask({ id: 'shorten-cleanup', type: 'cleanup_session', session_id: 'shorten-session',
      platform, close_owned: true });
    assert.deepEqual(env.closedWindows, [1]);
  });
}

test('a closed analysis tab is replaced', async () => {
  const env = setup();
  await env.task('analysis', 'context');
  env.tabs.clear();
  await env.task('translation', 'batch');
  assert.equal(env.created(), 2);
  assert.deepEqual([...env.sentTo].sort(), [1, 2]);
});

test('analysis tabs are not transferred across platforms', async () => {
  const env = setup();
  await env.task('analysis', 'context', 'gemini');
  await env.task('translation', 'batch', 'chatgpt');
  assert.equal(env.created(), 2);
  assert.deepEqual([...env.sentTo].sort(), [1, 2]);
});

const flush = async () => { for (let i = 0; i < 80; i++) await Promise.resolve(); };
const batchTask = (id, platform = 'chatgpt') => ({
  id, type: 'translate', session_id: `session-${id}`, operation: 'batch',
  isolated: true, platform, temporary_chat: true, prompt: 'Test'
});

for (const platform of ['chatgpt', 'gemini']) {
  test(`${platform}: parallel replies remain isolated and both sessions close`, async () => {
    const env = setup({ holdReplies: true });
    // An existing user tab must not be used or closed by isolated workers.
    env.tabs.set(99, { id: 99, windowId: 100, url: platform === 'chatgpt' ? 'https://chatgpt.com/' : 'https://gemini.google.com/app' });
    const first = env.executeTask(batchTask('first', platform));
    const second = env.executeTask(batchTask('second', platform));
    await flush();
    assert.deepEqual([...env.sentTo].sort(), [1, 2]);
    env.progress(1);
    assert.equal(env.stored.task_progress.task_id, 'first');
    env.progress(2);
    assert.equal(env.stored.task_progress.task_id, 'second');
    env.progress(99);
    assert.equal(env.stored.task_progress.task_id, 'second');
    env.replies.get(2)({ success: true, text: 'second answer' });
    await second;
    assert.equal(env.activeTasks.size, 1);
    env.replies.get(1)({ success: true, text: 'first answer' });
    await first;
    assert.deepEqual(env.results.map(r => [r.task_id, r.text]), [['second', 'second answer'], ['first', 'first answer']]);
    assert.equal(env.tabs.size, 1);
    assert.ok(env.tabs.has(99));
    assert.ok(env.results.filter(row => row.task_id.startsWith('cleanup-')).every(row => row.success));
    assert.deepEqual(env.closedWindows, [2, 1]);
  });
}

test('polling starts at most four tasks and fills a freed slot', async () => {
  const queue = ['a', 'b', 'c', 'd', 'e'].map(id => batchTask(id));
  const env = setup({ holdReplies: true, queue });
  for (let i = 0; i < 4; i++) await env.pollCycle();
  await flush();
  await env.pollCycle();
  assert.equal(env.activeTasks.size, 4);
  assert.equal(queue.length, 1);
  assert.equal(env.created(), 4);
  env.replies.get(2)({ success: true, text: 'b answer' });
  await flush();
  await env.pollCycle();
  await flush();
  assert.equal(env.activeTasks.size, 4);
  assert.equal(queue.length, 0);
  assert.deepEqual([...env.sentTo].sort(), [1, 2, 3, 4, 5]);
  env.replies.get(1)({ success: true, text: 'a answer' });
  env.replies.get(3)({ success: true, text: 'c answer' });
  env.replies.get(4)({ success: true, text: 'd answer' });
  env.replies.get(5)({ success: true, text: 'e answer' });
  await flush();
  assert.equal(env.activeTasks.size, 0);
});

test('canceling one worker aborts its own tab and ignores a late answer', async () => {
  const env = setup({ holdReplies: true });
  const first = env.executeTask(batchTask('first'));
  const second = env.executeTask(batchTask('second'));
  await flush();
  env.handleCanceledIds(['first']);
  await first;
  assert.deepEqual(env.aborted, [1]);
  assert.equal(env.activeTasks.size, 1);
  assert.ok(env.tabs.has(2));
  env.replies.get(1)({ success: true, text: 'late answer' });
  env.replies.get(2)({ success: true, text: 'second answer' });
  await second;
  await flush();
  assert.deepEqual(env.results.map(r => [r.task_id, r.success]), [['first', false], ['second', true]]);
  assert.equal(env.tabs.size, 0);
});

test('a canceled worker never submits even when tab creation finishes later', async () => {
  const env = setup({ holdReplies: true });
  const task = env.executeTask(batchTask('first'));
  env.handleCanceledIds(['first']);
  await task;
  await flush();
  assert.deepEqual(env.sentTo, []);
  assert.equal(env.tabs.size, 0);
  assert.equal(env.results.length, 1);
  assert.equal(env.results[0].success, false);
});

test('only one parallel worker can claim the dedicated analysis conversation', async () => {
  const env = setup();
  await env.task('analysis', 'context');
  await Promise.all([env.handleTask(batchTask('first')), env.handleTask(batchTask('second'))]);
  assert.equal(env.created(), 2);
  assert.equal(env.sentTo[0], 1);
  assert.deepEqual(env.sentTo.slice(1).sort(), [1, 2]);
  assert.equal(env.tabs.size, 0);
});

test('a disconnected tab reports failure without recreating or resending', async () => {
  const env = setup({ disconnectedFirstTab: true });
  await env.executeTask(batchTask('first'));
  assert.equal(env.created(), 1);
  assert.deepEqual(env.closedWindows, [1]);
  assert.equal(env.tabs.size, 0);
  assert.equal(env.results.length, 1);
  assert.equal(env.results[0].success, false);
});

test('diagnostics inspect assigned tabs and leave unrelated tabs alone', async () => {
  const env = setup({ holdReplies: true });
  env.tabs.set(99, { id: 99, url: 'https://chatgpt.com/' });
  const running = env.executeTask(batchTask('first'));
  await flush();
  await env.executeTask({ id: 'diagnostic', type: 'diagnose_tasks' });
  const snapshot = JSON.parse(env.results[0].text);
  assert.equal(snapshot.length, 1);
  assert.equal(snapshot[0].task_id, 'first');
  assert.equal(snapshot[0].tab_id, 1);
  assert.equal(snapshot[0].reply_chars, 30);
  assert.deepEqual(env.sentTo, [1]);
  assert.ok(env.tabs.has(99));
  env.replies.get(1)({ success: true, text: 'answer' });
  await running;
});

for (const platform of ['chatgpt', 'gemini']) {
  test(`${platform}: four workers retain their conversations across three waves`, async () => {
    const env = setup({ holdReplies: true });
    env.tabs.set(99, { id: 99, url: 'https://chatgpt.com/' });
    for (let wave = 0; wave < 3; wave++) {
      const jobs = Array.from({length: 4}, (_, i) => env.executeTask({
        ...batchTask(`wave-${wave}-${i}`, platform), session_id: `worker-${i}`,
        keep_open: true, reuse_chat: true, shared_prompt: 'Approved rules', batch_prompt: `wave-${wave}-${i}`
      }));
      await flush();
      assert.equal(env.created(), 4);
      assert.equal(env.activeTasks.size, 4);
      // Finish out of order. Each subsequent wave must use these same tabs.
      for (const id of [4, 2, 1, 3]) env.replies.get(id)({ success: true, text: 'answer' });
      await Promise.all(jobs);
      assert.equal(env.tabs.size, 5);
    }
    assert.equal(env.freshChats.length, 4);
    assert.equal(env.sentTo.length, 12);
    assert.ok(env.sentMessages.every(message => message.shared_prompt === 'Approved rules'));
    assert.ok(env.sentMessages.every(message => typeof message.batch_prompt === 'string'));
    assert.equal(env.closedWindows.length + env.closedTabs.length, 0);
    for (let i = 0; i < 4; i++) await env.executeTask({
      id: `cleanup-${i}`, type: 'cleanup_session', session_id: `worker-${i}`, close_owned: true
    });
    assert.equal(env.tabs.size, 1);
    assert.ok(env.tabs.has(99));
  });
}

test('a failed fresh-chat verification never sends the batch into old history', async () => {
  const env = setup({ failNewChat: true });
  await env.executeTask({ ...batchTask('first'), keep_open: true, new_chat: true });
  assert.equal(env.created(), 1);
  assert.equal(env.freshChats.length, 2); // UI attempt and same-tab navigation fallback.
  assert.deepEqual(env.sentTo, []);
  assert.equal(env.results[0].success, false);
  assert.equal(env.tabs.size, 0);
});

test('session cleanup cancels a busy worker and prevents late reopening/submission', async () => {
  const env = setup({ holdReplies: true });
  const task = { ...batchTask('first'), keep_open: true, new_chat: true };
  const running = env.executeTask(task);
  await flush();
  await env.executeTask({ id: 'cleanup', type: 'cleanup_session', session_id: task.session_id, close_owned: true });
  await running;
  env.replies.get(1)({ success: true, text: 'late' });
  await flush();
  assert.equal(env.tabs.size, 0);
  assert.equal(env.results.filter(r => r.task_id === 'first' && r.success).length, 0);
  await env.executeTask({ ...task, id: 'late-job' });
  assert.equal(env.tabs.size, 0);
  assert.equal(env.sentTo.length, 1);
});

test('malformed completed output is read again from the same task without resending', async () => {
  const env = setup();
  await env.executeTask({ ...batchTask('first'), expected_cues: 2 });
  assert.deepEqual(env.sentTo, [1]);
  assert.deepEqual(env.rereads, ['first']);
  assert.equal(env.results[0].text, '1. First\n2. Second');
});

for (const platform of ['chatgpt', 'gemini']) {
  test(`${platform}: retry, changed rules and a replaced tab reinitialize in the same worker`, async () => {
    const env = setup();
    const task = { ...batchTask('first', platform), session_id: 'worker-one',
      keep_open: true, reuse_chat: true, shared_prompt: 'Rules A', batch_prompt: 'First batch' };
    await env.executeTask(task);
    await env.executeTask({ ...task, id: 'second', batch_prompt: 'Second batch' });
    assert.equal(env.freshChats.length, 1);
    await env.executeTask({ ...task, id: 'retry', new_chat: true });
    assert.equal(env.freshChats.length, 2);
    await env.executeTask({ ...task, id: 'changed', shared_prompt: 'Rules B' });
    assert.equal(env.freshChats.length, 3);
    assert.equal(env.created(), 1);
    env.tabs.clear();
    await env.executeTask({ ...task, id: 'replacement', shared_prompt: 'Rules B' });
    assert.equal(env.freshChats.length, 4);
    assert.equal(env.created(), 2);
  });
}

test('chatgpt: a continuation does not navigate away from the assigned conversation URL', async () => {
  const env = setup();
  const task = { ...batchTask('first'), session_id: 'worker-one',
    keep_open: true, reuse_chat: true, shared_prompt: 'Rules', batch_prompt: 'Batch' };
  await env.executeTask(task);
  env.tabs.get(1).url = 'https://chatgpt.com/c/current-conversation';
  await env.executeTask({ ...task, id: 'second' });
  assert.equal(env.freshChats.length, 1);
  assert.equal(env.updatedTabs.filter(update => update.changes.url).length, 0);
});

test('dedicated window opens with focused:true and subsequent reuse does not steal focus', async () => {
  const env = setup();
  const task = { ...batchTask('first'), session_id: 'worker-focus',
    keep_open: true, reuse_chat: true, shared_prompt: 'Rules', batch_prompt: 'Batch 1' };
  await env.executeTask(task);
  assert.equal(env.createdWindowOptions.length, 1);
  assert.equal(env.createdWindowOptions[0].focused, true);
  assert.equal(env.createdWindowOptions[0].type, 'popup');
  assert.ok(env.windowUpdates.some(u => u.id === 1 && u.changes.focused === true));
  const updatesBeforeReuse = env.windowUpdates.length;
  await env.executeTask({ ...task, id: 'second', batch_prompt: 'Batch 2' });
  assert.equal(env.createdWindowOptions.length, 1);
  assert.equal(env.windowUpdates.slice(updatesBeforeReuse).some(u => u.changes.focused === true), false, 'reuse must not pass focused:true');
});

test('reusing a minimized session window restores state:normal without stealing focus', async () => {
  const env = setup();
  const task = { ...batchTask('first'), session_id: 'worker-min',
    keep_open: true, reuse_chat: true, shared_prompt: 'Rules', batch_prompt: 'Batch 1' };
  await env.executeTask(task);
  const updatesBeforeReuse = env.windowUpdates.length;
  env.windowStates.set(1, 'minimized');
  await env.executeTask({ ...task, id: 'second', batch_prompt: 'Batch 2' });
  assert.deepEqual(env.windowUpdates.slice(updatesBeforeReuse), [{ id: 1, changes: { state: 'normal' } }]);
  assert.equal(env.windowStates.get(1), 'normal');
});

test('GET_BRIDGE_STATE wakes polling and returns bridge status and active windows', async () => {
  const env = setup({ holdReplies: true, extensionConnected: true });
  const running = env.executeTask({ ...batchTask('first'), session_id: 'worker-bridge', keep_open: true });
  await flush();
  const state = await env.sendRuntimeMessage({ action: 'GET_BRIDGE_STATE' });
  assert.deepEqual(state, {
    serverReachable: true,
    extensionConnected: true,
    activeTaskCount: 1,
    activeWindowIds: [1]
  });
  env.replies.get(1)({ success: true, text: 'done' });
  await running;
});

test('FOCUS_ACTIVE_WINDOWS focuses and un-minimizes active session windows', async () => {
  const env = setup({ holdReplies: true });
  const running = env.executeTask({ ...batchTask('first'), session_id: 'worker-focus-cmd', keep_open: true });
  await flush();
  const updatesBeforeFocus = env.windowUpdates.length;
  env.windowStates.set(1, 'minimized');
  const res = await env.sendRuntimeMessage({ action: 'FOCUS_ACTIVE_WINDOWS' });
  assert.deepEqual(res, { ok: true, focusedCount: 1 });
  assert.deepEqual(env.windowUpdates.slice(updatesBeforeFocus), [{ id: 1, changes: { state: 'normal', focused: true } }]);
  assert.equal(env.windowStates.get(1), 'normal');
  env.replies.get(1)({ success: true, text: 'done' });
  await running;
});

test('parallel isolated workers tile across 4 distinct positions and reuse freed slot 0', async () => {
  const env = setup({ holdReplies: true });
  const workers = ['w0', 'w1', 'w2', 'w3'].map(id => env.executeTask(batchTask(id)));
  await flush();
  assert.equal(env.createdWindowOptions.length, 4);
  const positions = env.createdWindowOptions.map(opt => `${opt.left},${opt.top}`);
  assert.equal(new Set(positions).size, 4, `expected 4 distinct coordinates, got ${positions.join(' | ')}`);
  for (const opt of env.createdWindowOptions) {
    assert.ok(opt.left >= 0 && opt.top >= 0, `expected non-negative coords, got ${opt.left},${opt.top}`);
    assert.ok(opt.width >= 500 && opt.height >= 500, `expected valid size, got ${opt.width}x${opt.height}`);
  }
  for (const id of [1, 2, 3, 4]) {
    env.replies.get(id)({ success: true, text: `done-${id}` });
  }
  await Promise.all(workers);
  await flush();

  const fifth = env.executeTask(batchTask('w4'));
  await flush();
  assert.equal(env.createdWindowOptions.length, 5);
  assert.equal(
    `${env.createdWindowOptions[4].left},${env.createdWindowOptions[4].top}`,
    positions[0],
    '5th worker after freeing all slots should reuse slot 0 position'
  );
  env.replies.get(5)({ success: true, text: 'done-5' });
  await fifth;
});

test('CAPCAP_TASK_RESULT posts orphaned result to /result when activeTasks is empty and deduplicates repeated posts', async () => {
  const env = setup();
  assert.equal(env.activeTasks.size, 0);
  await env.sendRuntimeMessage({
    type: 'CAPCAP_TASK_RESULT',
    task_id: 'orphan-1',
    platform: 'gemini',
    success: true,
    text: '1. Recovered reply'
  });
  await flush();
  assert.equal(env.results.length, 1);
  assert.deepEqual(env.results[0], {
    task_id: 'orphan-1',
    success: true,
    text: '1. Recovered reply',
    error: ''
  });

  await env.sendRuntimeMessage({
    type: 'CAPCAP_TASK_RESULT',
    task_id: 'orphan-1',
    platform: 'gemini',
    success: true,
    text: '1. Duplicate reply'
  });
  await flush();
  assert.equal(env.results.length, 1);
});

test('postResult retries after a failed /result response and succeeds on retry', async () => {
  const env = setup({ failResultCount: 2 });
  const ok = await env.postResult('retry-1', true, '1. Retried text', '');
  assert.equal(ok, true);
  assert.equal(env.results.length, 1);
  assert.deepEqual(env.results[0], {
    task_id: 'retry-1',
    success: true,
    text: '1. Retried text',
    error: ''
  });
});

test('CAPCAP_PROGRESS forwards phase transitions to /progress', async () => {
  const env = setup();
  await env.sendRuntimeMessage({
    type: 'CAPCAP_PROGRESS',
    task_id: 'prog-1',
    platform: 'gemini',
    phase: 'typing',
    chars: 120
  });
  await env.sendRuntimeMessage({
    type: 'CAPCAP_PROGRESS',
    task_id: 'prog-1',
    platform: 'gemini',
    phase: 'waiting_reply',
    chars: 45,
    generating: true,
    complete: false,
    streaming: true,
    reply_count: 1,
    visibility: 'visible',
    lang: 'vi'
  });
  await env.sendRuntimeMessage({
    type: 'CAPCAP_PROGRESS',
    task_id: 'prog-1',
    platform: 'gemini',
    phase: 'waiting_reply',
    chars: 60,
    generating: true
  });
  await env.sendRuntimeMessage({
    type: 'CAPCAP_PROGRESS',
    task_id: 'prog-1',
    platform: 'gemini',
    phase: 'reply_received',
    chars: 90,
    complete: true,
    streaming: false,
    reply_count: 1
  });
  await flush();
  assert.deepEqual(env.progressPosts.map(p => p.phase), ['typing', 'waiting_reply', 'reply_received']);
  assert.equal(env.progressPosts[1].task_id, 'prog-1');
  assert.equal(env.progressPosts[1].streaming, true);
  assert.equal(env.progressPosts[1].complete, false);
  assert.equal(env.progressPosts[1].reply_count, 1);
  assert.equal(env.progressPosts[1].visibility, 'visible');
  assert.equal(env.progressPosts[1].lang, 'vi');
});
