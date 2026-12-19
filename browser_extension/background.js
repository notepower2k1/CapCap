/**
 * CapCap Web AI Translator Bridge - Background Service Worker
 * Coordinates tasks between CapCap Desktop (127.0.0.1:18765) and Web AI platforms (ChatGPT & Gemini)
 */

const BRIDGE_BASE_URL = "http://127.0.0.1:18765";
const POLL_INTERVAL_MS = 1500;
const HEARTBEAT_INTERVAL_MS = 3000;
const TAB_LOAD_TIMEOUT_MS = 30000;

// Track tab IDs for each translation session: session_id -> tabId
let sessionTabs = {};
const sessionWindows = {};
const sessionWindowSlots = {};
const pinnedWindows = {};
// Analysis/review and translation use different desktop provider instances.
// Retain the successful analysis tab so the next stage can take ownership.
const contextSessions = {};

// Polling lock and state
let isPolling = false;
const activeTasks = new Map();
const MAX_ACTIVE_TASKS = 4;
const closedSessions = new Set();
const postedTaskIds = new Set();
const lastProgressForward = new Map();
let pollTimerId = null;

// Heartbeat lock and state
let isHeartbeating = false;
let heartbeatTimerId = null;

// Clean up stale session tabs when closed
chrome.tabs.onRemoved.addListener((closedTabId) => {
  for (const [sessionId, tabId] of Object.entries(sessionTabs)) {
    if (tabId === closedTabId) {
      delete sessionTabs[sessionId];
      delete sessionWindows[sessionId];
      delete sessionWindowSlots[sessionId];
      console.log(`[CapCap Bridge] Session tab closed: ${sessionId} -> tabId ${closedTabId}`);
    }
  }
  for (const [platform, pinned] of Object.entries(pinnedWindows)) {
    if (pinned && pinned.tabId === closedTabId) {
      delete pinnedWindows[platform];
      console.log(`[CapCap Bridge] Pinned tab closed: ${platform} -> tabId ${closedTabId}`);
    }
  }
});

// Clean up stale session windows when closed
if (chrome.windows && chrome.windows.onRemoved) {
  chrome.windows.onRemoved.addListener((closedWinId) => {
    for (const [sessionId, winId] of Object.entries(sessionWindows)) {
      if (winId === closedWinId) {
        delete sessionWindows[sessionId];
        delete sessionWindowSlots[sessionId];
        delete sessionTabs[sessionId];
        console.log(`[CapCap Bridge] Session window closed: ${sessionId} -> winId ${closedWinId}`);
      }
    }
    for (const [platform, pinned] of Object.entries(pinnedWindows)) {
      if (pinned && pinned.windowId === closedWinId) {
        delete pinnedWindows[platform];
        console.log(`[CapCap Bridge] Pinned window closed: ${platform} -> winId ${closedWinId}`);
      }
    }
  });
}

function allocateWindowSlot(sessionId) {
  const used = new Set(Object.values(sessionWindowSlots));
  let slot = -1;
  for (let i = 0; i < MAX_ACTIVE_TASKS; i++) {
    if (!used.has(i)) {
      slot = i;
      break;
    }
  }
  if (slot === -1) {
    slot = Object.keys(sessionWindowSlots).length % MAX_ACTIVE_TASKS;
  }
  sessionWindowSlots[sessionId] = slot;
  return slot;
}

async function computeDedicatedWindowBounds(sessionId, isolated) {
  const slot = isolated ? allocateWindowSlot(sessionId) : 0;
  let ref = null;
  try {
    if (chrome.windows && chrome.windows.getLastFocused) {
      ref = await chrome.windows.getLastFocused();
    }
  } catch (_) {
    ref = null;
  }
  const baseLeft = Math.max(0, Number.isFinite(ref?.left) ? ref.left : 40);
  const baseTop = Math.max(0, Number.isFinite(ref?.top) ? ref.top : 40);
  const availW = Math.max(800, Number.isFinite(ref?.width) ? ref.width : 1280);
  const availH = Math.max(600, Number.isFinite(ref?.height) ? ref.height : 800);

  if (!isolated) {
    const width = Math.min(960, Math.max(540, Math.floor(availW * 0.72)));
    const height = Math.min(760, Math.max(520, Math.floor(availH * 0.82)));
    return {
      width,
      height,
      left: Math.max(0, Math.round(baseLeft + 40)),
      top: Math.max(0, Math.round(baseTop + 40))
    };
  }

  const width = Math.min(720, Math.max(520, Math.floor(availW * 0.56)));
  const height = Math.min(680, Math.max(500, Math.floor(availH * 0.72)));
  const maxX = Math.max(0, availW - width);
  const maxY = Math.max(0, availH - height);
  const col = slot % 2;
  const row = Math.floor(slot / 2) % 2;
  const left = Math.max(0, Math.round(baseLeft + (col === 0 ? Math.min(row * 60, maxX) : Math.max(maxX, 60))));
  const top = Math.max(0, Math.round(baseTop + (row === 0 ? Math.min(col * 48, maxY) : Math.max(maxY, 48))));
  return { width, height, left, top };
}

/**
 * Ensure a dedicated window is visible (un-minimize if minimized, optionally focus)
 */
async function ensureWindowVisible(winId, { focus = false } = {}) {
  if (!winId || !chrome.windows || !chrome.windows.update) return false;
  try {
    const updateInfo = {};
    if (chrome.windows.get) {
      const win = await chrome.windows.get(winId);
      if (win?.state === "minimized") {
        updateInfo.state = "normal";
      }
    }
    if (focus) {
      updateInfo.focused = true;
    }
    if (Object.keys(updateInfo).length > 0) {
      await chrome.windows.update(winId, updateInfo);
      return true;
    }
    return false;
  } catch (e) {
    return false;
  }
}

/**
 * Update connection state and sync status in chrome.storage.local
 */
async function updateStoredStatus(connected, syncState = null) {
  try {
    const update = {
      connected,
      last_sync: Date.now()
    };
    if (syncState) {
      update.sync_state = syncState;
    }
    await chrome.storage.local.set(update);
  } catch (err) {
    console.warn("[CapCap Bridge] Error updating storage:", err);
  }
}

/**
 * Wait for a browser tab to complete loading
 */
function waitForTabLoad(tabId, timeoutMs = TAB_LOAD_TIMEOUT_MS) {
  return new Promise((resolve, reject) => {
    let timer = null;

    const listener = (updatedTabId, changeInfo, tab) => {
      if (updatedTabId === tabId && changeInfo.status === "complete") {
        chrome.tabs.onUpdated.removeListener(listener);
        if (timer) clearTimeout(timer);
        resolve(tab);
      }
    };

    chrome.tabs.onUpdated.addListener(listener);

    timer = setTimeout(async () => {
      chrome.tabs.onUpdated.removeListener(listener);
      try {
        const tab = await chrome.tabs.get(tabId);
        if (tab && tab.status === "complete") {
          resolve(tab);
          return;
        }
      } catch (e) {
        // Tab may have closed
      }
      reject(new Error(`Timeout waiting for tab ${tabId} to load`));
    }, timeoutMs);
    // The tab can finish before onUpdated was registered (especially on reuse).
    chrome.tabs.get(tabId).then(tab => {
      if (tab?.status === "complete") listener(tabId, { status: "complete" }, tab);
    }).catch(() => {});
  });
}

/**
 * Send message to tab with automatic content.js injection fallback
 */
async function sendMessageWithInjection(tabId, message) {
  try {
    return await chrome.tabs.sendMessage(tabId, message);
  } catch (initialErr) {
    console.log(`[CapCap Bridge] Direct sendMessage failed, attempting injection for tab ${tabId}...`);
    try {
      await chrome.scripting.executeScript({
        target: { tabId },
        files: ["content.js"]
      });
      // Small pause to allow content script initialization
      await new Promise((r) => setTimeout(r, 300));
      return await chrome.tabs.sendMessage(tabId, message);
    } catch (injectErr) {
      console.error(`[CapCap Bridge] Script injection and send failed for tab ${tabId}:`, injectErr);
      throw injectErr;
    }
  }
}

function normalizeAccountIndex(val) {
  if (val === null || val === undefined) return "0";
  const text = String(val).trim();
  if (!text) return "0";
  if (!/^[+-]?\d+$/.test(text)) return "0";
  const num = parseInt(text, 10);
  if (!Number.isFinite(num) || num < 0) return "0";
  return String(Math.min(9, Math.max(0, num)));
}

function buildPlatformUrl(platform, { temporaryChat = true, accountIndex = "0", model = "" } = {}) {
  const platStr = String(platform || "gemini").trim().toLowerCase();
  const isChatGPT = platStr.includes("chatgpt") || platStr.includes("gpt");
  if (isChatGPT) {
    const params = [];
    if (temporaryChat) params.push("temporary-chat=true");
    const cleanModel = String(model || "").trim();
    if (cleanModel) {
      const encodedModel = encodeURIComponent(cleanModel)
        .replace(/[!'()*]/g, (ch) => "%" + ch.charCodeAt(0).toString(16).toUpperCase());
      params.push("model=" + encodedModel);
    }
    return params.length ? `https://chatgpt.com/?${params.join("&")}` : "https://chatgpt.com/";
  }
  const acct = normalizeAccountIndex(accountIndex);
  return acct === "0" ? "https://gemini.google.com/app" : `https://gemini.google.com/u/${acct}/app`;
}

function extractGeminiAccountEmailFromHtml(html) {
  const text = String(html || "");
  try {
    const wizMatch = text.match(
      /\\?"oPEP7c\\?"\s*:\s*\\?"([A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,})\\?"/i
    );
    if (wizMatch && wizMatch[1]) return wizMatch[1].trim();
  } catch (_) {}
  try {
    const ariaLabelRegex = /aria-label\s*=\s*(?:"([^"]*)"|'([^']*)')/gi;
    let match;
    while ((match = ariaLabelRegex.exec(text)) !== null) {
      const label = match[1] || match[2] || "";
      const emailMatch = label.match(/[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}/);
      if (emailMatch) return emailMatch[0].trim();
    }
  } catch (_) {}
  try {
    const lower = text.toLowerCase();
    const ariaIndex = lower.indexOf("aria-label");
    if (ariaIndex !== -1) {
      const ariaChunk = text.slice(ariaIndex, ariaIndex + 400);
      const emailMatch = ariaChunk.match(/[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}/);
      if (emailMatch) return emailMatch[0].trim();
    }
  } catch (_) {}
  return "";
}

function extractGeminiGaiaIdFromHtml(html) {
  const text = String(html || "");
  try {
    const match = text.match(/\\?"S06Grb\\?"\s*:\s*\\?"([^"\\]+)\\?"/i);
    if (match && match[1]) return match[1].trim();
  } catch (_) {}
  return "";
}

function tabMatchesGeminiAccount(url, accountIndex) {
  if (!url) return false;
  let parsed;
  try {
    parsed = new URL(url);
  } catch (_) {
    return false;
  }
  if (!parsed.hostname.includes("gemini.google.com")) return false;
  const acct = normalizeAccountIndex(accountIndex);
  const path = parsed.pathname || "";
  if (acct === "0") {
    return path === "/app" || path.startsWith("/app/") || path.startsWith("/u/0/");
  }
  return path.startsWith(`/u/${acct}/`);
}

function tabMatchesChatGPTModel(url, model) {
  const clean = String(model || "").trim();
  if (!clean) return true;
  try {
    return new URL(url).searchParams.get("model") === clean;
  } catch (_) {
    return false;
  }
}

/**
 * Find or create a matching tab for platform
 */
async function getOrCreateTabForPlatform(platform, sessionId, temporaryChat = true, foreground = false, isolated = false, preserveConversation = false, accountIndex = "0", model = "") {
  const isChatGPT = platform === "chatgpt";
  const targetDomainPattern = isChatGPT ? ["chatgpt.com", "chat.openai.com"] : ["gemini.google.com"];
  const targetUrl = buildPlatformUrl(platform, { temporaryChat, accountIndex, model });

  // --- Dedicated Window Mode ---
  // (a) If sessionTabs[sessionId] still exists and URL matches platform domain -> reuse it WITHOUT stealing focus
  const existingTabId = sessionTabs[sessionId];
  if (existingTabId) {
    try {
      const existingTab = await chrome.tabs.get(existingTabId);
      if (existingTab && existingTab.url) {
        const matches = targetDomainPattern.some((d) => existingTab.url.includes(d));
        if (matches) {
          if (!isChatGPT) {
            if (!tabMatchesGeminiAccount(existingTab.url, accountIndex)) {
              await chrome.tabs.update(existingTab.id, { url: targetUrl });
              await waitForTabLoad(existingTab.id);
            }
          } else if (!preserveConversation) {
            const needsTempNavigate = temporaryChat && !existingTab.url.includes("temporary-chat=true");
            const needsModelNavigate = !!model && !tabMatchesChatGPTModel(existingTab.url, model);
            if (needsTempNavigate || needsModelNavigate) {
              await chrome.tabs.update(existingTab.id, { url: targetUrl });
              await waitForTabLoad(existingTab.id);
            }
          }
          await ensureWindowVisible(sessionWindows[sessionId] || existingTab.windowId, { focus: false });
          return existingTab.id;
        }
      }
    } catch (e) {
      // Tab no longer exists, clear stale mapping
      delete sessionTabs[sessionId];
      delete sessionWindows[sessionId];
      delete sessionWindowSlots[sessionId];
    }
  }

  // (b) If pinnedWindows[platform] exists and its tab is still alive and matches the platform domain, reuse it WITHOUT stealing focus
  const pinned = isolated ? null : pinnedWindows[platform];
  if (pinned && pinned.tabId) {
    try {
      const pinnedTab = await chrome.tabs.get(pinned.tabId);
      if (pinnedTab && pinnedTab.url) {
        const matches = targetDomainPattern.some((d) => pinnedTab.url.includes(d));
        if (matches) {
          sessionTabs[sessionId] = pinnedTab.id;
          if (!isChatGPT) {
            if (!tabMatchesGeminiAccount(pinnedTab.url, accountIndex)) {
              await chrome.tabs.update(pinnedTab.id, { url: targetUrl });
              await waitForTabLoad(pinnedTab.id);
            }
          } else if (!preserveConversation) {
            const needsTempNavigate = temporaryChat && !pinnedTab.url.includes("temporary-chat=true");
            const needsModelNavigate = !!model && !tabMatchesChatGPTModel(pinnedTab.url, model);
            if (needsTempNavigate || needsModelNavigate) {
              await chrome.tabs.update(pinnedTab.id, { url: targetUrl });
              await waitForTabLoad(pinnedTab.id);
            }
          }
          await ensureWindowVisible(pinned.windowId || pinnedTab.windowId, { focus: false });
          return pinnedTab.id;
        } else {
          delete pinnedWindows[platform];
        }
      }
    } catch (e) {
      delete pinnedWindows[platform];
    }
  }

  // (c) Otherwise create a new dedicated popup window:
  // Do NOT search for/reuse the user's existing gemini/chatgpt tabs in window mode.
  // Do NOT minimize the window (minimized windows are treated as hidden by Chrome and get throttled).
  console.log(`[CapCap Bridge] Creating dedicated window for ${platform}: ${targetUrl}`);
  try {
    const bounds = await computeDedicatedWindowBounds(sessionId, isolated);
    const win = await chrome.windows.create({
      url: targetUrl,
      type: "popup",
      focused: true,
      ...bounds
    });
    await ensureWindowVisible(win.id, { focus: true });
    const tabId = (win.tabs && win.tabs[0] && win.tabs[0].id) ||
      (await chrome.tabs.query({ windowId: win.id }))[0]?.id;

    if (!tabId) {
      throw new Error("Created window did not return a valid tab");
    }

    sessionWindows[sessionId] = win.id;
    sessionTabs[sessionId] = tabId;
    await waitForTabLoad(tabId);
    // Wait an extra 1.5s for initial Single-Page-App hydration
    await new Promise((r) => setTimeout(r, 1500));
    return tabId;
  } catch (winErr) {
    delete sessionWindowSlots[sessionId];
    console.warn("[CapCap Bridge] chrome.windows.create failed, falling back to tab:", winErr);
    // Fall back to creating a normal tab
    const newTab = await chrome.tabs.create({ url: targetUrl, active: true });
    sessionTabs[sessionId] = newTab.id;
    await waitForTabLoad(newTab.id);
    await new Promise((r) => setTimeout(r, 1500));
    return newTab.id;
  }
}

/**
 * Post task execution result back to CapCap server
 */
async function postResult(taskId, success, text = "", error = "") {
  const normalizedId = taskId !== undefined && taskId !== null && taskId !== "" ? String(taskId) : "";
  if (normalizedId && postedTaskIds.has(normalizedId)) {
    return true;
  }
  const payload = {
    task_id: taskId,
    success: !!success,
    text: text || "",
    error: error || ""
  };
  const retryDelaysMs = [300, 800];
  for (let attempt = 0; attempt < 3; attempt++) {
    try {
      const response = await fetch(`${BRIDGE_BASE_URL}/result`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(payload)
      });
      if (response.ok) {
        if (normalizedId) {
          postedTaskIds.add(normalizedId);
          if (postedTaskIds.size > 200) {
            postedTaskIds.delete(postedTaskIds.values().next().value);
          }
        }
        return true;
      }
    } catch (err) {
      console.error(`[CapCap Bridge] Failed to post task result (attempt ${attempt + 1}/3):`, err);
    }
    if (attempt < retryDelaysMs.length) {
      await new Promise((r) => setTimeout(r, retryDelaysMs[attempt]));
    }
  }
  return false;
}

/**
 * Handle list of canceled task IDs from CapCap server
 */
function handleCanceledIds(ids) {
  if (!ids || !Array.isArray(ids)) return;
  for (const task of activeTasks.values()) {
    if (!ids.some(id => String(id) === String(task.id))) continue;
    task.canceled = true;
    task.cancel?.(new Error("Task canceled by CapCap"));
  }
}

/**
 * Independent heartbeat cycle to maintain connection liveness and receive cancellations
 */
async function heartbeatCycle() {
  if (isHeartbeating) return;
  isHeartbeating = true;

  try {
    const controller = new AbortController();
    const timeoutId = setTimeout(() => controller.abort(), 2500);

    const response = await fetch(`${BRIDGE_BASE_URL}/heartbeat?platforms=gemini,chatgpt`, {
      method: "GET",
      signal: controller.signal
    });
    clearTimeout(timeoutId);

    if (response.ok) {
      const data = await response.json();
      await updateStoredStatus(true, data.sync_state || null);
      if (data && Array.isArray(data.canceled_task_ids)) {
        handleCanceledIds(data.canceled_task_ids);
      }
    } else {
      await updateStoredStatus(false);
    }
  } catch (err) {
    // Network errors occur naturally when CapCap is closed
    await updateStoredStatus(false);
  } finally {
    isHeartbeating = false;
  }
}

/**
 * Handle a received task from CapCap
 */
async function handleTask(task, currentTask = { id: task.id, tabId: null }) {
  let retainSession = false;
  console.log(`[CapCap Bridge] Handling task: id=${task.id}, type=${task.type}, platform=${task.platform}`);

  try {
    if (task.type === "diagnose_tasks") {
      // Read only the tabs already assigned to active bridge jobs.
      const snapshots = [];
      for (const execution of activeTasks.values()) {
        if (!execution.tabId || execution.canceled) continue;
        try {
          const results = await chrome.scripting.executeScript({
            target: { tabId: execution.tabId },
            func: () => {
              const selectors = '[data-markdown-text-style="assistant-message"], [data-dil-response], [data-message-author-role="assistant"], [data-turn="assistant"], div.agent-turn, model-response';
              const reply = [...document.querySelectorAll(selectors)].at(-1);
              const ancestors = [];
              for (let node = reply, depth = 0; node && depth < 12 && node !== document.body; node = node.parentElement, depth++) {
                ancestors.push({ tag: node.tagName, attributes: [...node.attributes].map(a => [a.name, a.value]),
                  buttons: [...node.querySelectorAll('button, [role="button"]')].map(b => ({
                    label: b.getAttribute('aria-label'), testid: b.getAttribute('data-testid') || b.getAttribute('data-test-id'),
                    text: b.innerText?.slice(0, 120), width: b.offsetWidth, height: b.offsetHeight,
                  })) });
              }
              const turn = reply?.closest('article, model-response') || reply?.closest('[data-chatgpt-selection-message-id]')?.parentElement?.parentElement || reply?.parentElement?.parentElement;
              return { url: location.href, title: document.title.slice(0, 120), readyState: document.readyState,
                visibility: document.visibilityState, has_focus: document.hasFocus(),
                lang: document.documentElement?.lang || "",
                streaming_visible: [...document.querySelectorAll('[aria-busy="true"], [data-is-streaming="true"], .result-streaming, .streaming')].filter(el => el.offsetWidth > 0 || el.offsetHeight > 0 || el.getClientRects().length > 0).length,
                reply_chars: reply?.innerText?.length || 0, ancestors,
                turn_html: turn?.outerHTML?.slice(0, 90000) || '',
                alerts: [...document.querySelectorAll('[role="alert"]')].map(el => el.innerText?.slice(0, 500)),
              };
            }
          });
          snapshots.push({ task_id: execution.id, tab_id: execution.tabId, ...results[0]?.result });
        } catch (error) {
          snapshots.push({ task_id: execution.id, error: error.message });
        }
      }
      await postResult(task.id, true, JSON.stringify(snapshots));
      return;
    }
    if (task.type === "open_tab") {
      const platform = task.platform;
      const isChatGPT = platform === "chatgpt";
      const temporaryChat = task.temporary_chat !== false;
      const accountIndex = normalizeAccountIndex(task.account_index);
      const model = String(task.model || "").trim();
      const targetDomainPattern = isChatGPT ? ["chatgpt.com", "chat.openai.com"] : ["gemini.google.com"];
      const targetUrl = buildPlatformUrl(platform, { temporaryChat, accountIndex, model });

      let tabId;

      // Dedicated Window Mode
      const pinned = pinnedWindows[platform];
      let reused = false;
      if (pinned && pinned.tabId) {
        try {
          const existingTab = await chrome.tabs.get(pinned.tabId);
          if (existingTab && existingTab.url) {
            const matches = targetDomainPattern.some((d) => existingTab.url.includes(d));
            if (matches) {
              if (!isChatGPT) {
                if (!tabMatchesGeminiAccount(existingTab.url, accountIndex)) {
                  await chrome.tabs.update(existingTab.id, { url: targetUrl });
                  await waitForTabLoad(existingTab.id);
                }
              } else {
                const needsTempNavigate = temporaryChat && !existingTab.url.includes("temporary-chat=true");
                const needsModelNavigate = !!model && !tabMatchesChatGPTModel(existingTab.url, model);
                if (needsTempNavigate || needsModelNavigate) {
                  await chrome.tabs.update(existingTab.id, { url: targetUrl });
                  await waitForTabLoad(existingTab.id);
                }
              }
              const winId = pinned.windowId || existingTab.windowId;
              await ensureWindowVisible(winId, { focus: true });
              tabId = existingTab.id;
              reused = true;
            }
          }
        } catch (e) {
          // Tab no longer exists
        }
        if (!reused) {
          delete pinnedWindows[platform];
        }
      }

      if (!reused) {
        console.log(`[CapCap Bridge] Creating dedicated pinned window for ${platform}: ${targetUrl}`);
        try {
          const win = await chrome.windows.create({
            url: targetUrl,
            type: "popup",
            focused: true,
            width: 960,
            height: 760
          });
          await ensureWindowVisible(win.id, { focus: true });
          const createdTabId = (win.tabs && win.tabs[0] && win.tabs[0].id) ||
            (await chrome.tabs.query({ windowId: win.id }))[0]?.id;

          if (!createdTabId) {
            throw new Error("Created window did not return a valid tab");
          }

          tabId = createdTabId;
          pinnedWindows[platform] = { windowId: win.id, tabId };
          await waitForTabLoad(tabId);
          // Wait an extra 1.5s for initial Single-Page-App hydration
          await new Promise((r) => setTimeout(r, 1500));
        } catch (winErr) {
          console.warn("[CapCap Bridge] chrome.windows.create failed in open_tab, falling back to tab:", winErr);
          const newTab = await chrome.tabs.create({ url: targetUrl, active: true });
          tabId = newTab.id;
          pinnedWindows[platform] = { windowId: newTab.windowId || null, tabId };
          await waitForTabLoad(tabId);
          await new Promise((r) => setTimeout(r, 1500));
        }
      }

      if (currentTask && currentTask.id === task.id) {
        currentTask.tabId = tabId;
      }
      if (!isChatGPT && model) {
        try {
          await sendMessageWithInjection(tabId, {
            action: "CAPCAP_SELECT_MODEL",
            platform: "gemini",
            model: String(task.model).trim()
          });
        } catch (_) {
          // Model selection is best-effort; never fail opening the tab.
        }
      }
      await postResult(task.id, true, "opened");
      return;
    }

    if (task.type === "list_models") {
      const platform = task.platform === "chatgpt" ? "chatgpt" : "gemini";
      const isChatGPT = platform === "chatgpt";
      const temporaryChat = task.temporary_chat !== false;
      const accountIndex = normalizeAccountIndex(task.account_index);
      const targetDomainPattern = isChatGPT ? ["chatgpt.com", "chat.openai.com"] : ["gemini.google.com"];
      const targetUrl = buildPlatformUrl(platform, { temporaryChat, accountIndex, model: "" });

      let tabId = null;
      const pinned = pinnedWindows[platform];
      if (pinned && pinned.tabId) {
        try {
          const existingTab = await chrome.tabs.get(pinned.tabId);
          if (existingTab && existingTab.url) {
            const matchesDomain = targetDomainPattern.some((d) => existingTab.url.includes(d));
            const matchesAccount = isChatGPT || tabMatchesGeminiAccount(existingTab.url, accountIndex);
            if (matchesDomain && matchesAccount) {
              const winId = pinned.windowId || existingTab.windowId;
              await ensureWindowVisible(winId, { focus: true });
              tabId = existingTab.id;
            }
          }
        } catch (e) {
          delete pinnedWindows[platform];
        }
      }

      let createdTempWindowId = null;
      let createdTempTabId = null;
      try {
        if (!tabId) {
          console.log(`[CapCap Bridge] Creating temporary window for list_models ${platform}: ${targetUrl}`);
          try {
            const win = await chrome.windows.create({
              url: targetUrl,
              type: "popup",
              focused: true,
              width: 960,
              height: 760
            });
            createdTempWindowId = win.id;
            await ensureWindowVisible(win.id, { focus: true });
            const createdTabId = (win.tabs && win.tabs[0] && win.tabs[0].id) ||
              (await chrome.tabs.query({ windowId: win.id }))[0]?.id;
            if (!createdTabId) {
              throw new Error("Created window did not return a valid tab");
            }
            tabId = createdTabId;
            await waitForTabLoad(tabId);
            await new Promise((r) => setTimeout(r, 2000));
          } catch (winErr) {
            if (createdTempWindowId) {
              try {
                await chrome.windows.remove(createdTempWindowId);
              } catch (_) {}
              createdTempWindowId = null;
            }
            console.warn("[CapCap Bridge] chrome.windows.create failed in list_models, falling back to tab:", winErr);
            const newTab = await chrome.tabs.create({ url: targetUrl, active: true });
            createdTempTabId = newTab.id;
            tabId = newTab.id;
            await waitForTabLoad(tabId);
            await new Promise((r) => setTimeout(r, 2000));
          }
        }

        if (currentTask && currentTask.id === task.id) {
          currentTask.tabId = tabId;
        }

        let resp;
        try {
          resp = await sendMessageWithInjection(tabId, {
            action: "CAPCAP_LIST_MODELS",
            platform,
            account_index: accountIndex
          });
        } catch (err) {
          await postResult(task.id, false, "", err.message || String(err));
          return;
        }
        if (!resp) {
          await postResult(task.id, false, "", "No response received from page content script");
          return;
        }
        if (resp.ok === false || resp.error) {
          await postResult(task.id, false, "", resp.error || "Failed to list models");
          return;
        }
        await postResult(task.id, true, JSON.stringify(resp));
        return;
      } finally {
        if (createdTempWindowId) {
          try {
            await chrome.windows.remove(createdTempWindowId);
          } catch (_) {}
        }
        if (createdTempTabId) {
          try {
            await chrome.tabs.remove(createdTempTabId);
          } catch (_) {}
        }
        if (currentTask && currentTask.id === task.id) {
          currentTask.tabId = null;
        }
      }
    }

    if (task.type === "list_accounts") {
      const rawMax = parseInt(task.max_accounts, 10);
      const maxAccounts = Number.isFinite(rawMax) ? Math.max(1, Math.min(10, rawMax)) : 8;
      const accounts = [];
      const seenEmails = new Set();
      const seenGaiaIds = new Set();

      for (let i = 0; i < maxAccounts; i++) {
        const url = i === 0
          ? "https://gemini.google.com/u/0/app"
          : `https://gemini.google.com/u/${i}/app`;
        try {
          const resp = await fetch(url, { credentials: "include", redirect: "follow" });
          if (!resp || !resp.ok) break;
          let finalUrl;
          try {
            finalUrl = new URL(resp.url);
          } catch (_) {
            break;
          }
          if (finalUrl.hostname !== "gemini.google.com") break;
          if (i > 0 && !String(resp.url || "").includes(`/u/${i}/`)) break;
          const html = await resp.text();
          const email = extractGeminiAccountEmailFromHtml(html);
          const gaiaId = extractGeminiGaiaIdFromHtml(html);
          if (i > 0) {
            if (!email && !gaiaId) break;
            if (email && seenEmails.has(email.toLowerCase())) break;
            if (gaiaId && seenGaiaIds.has(gaiaId)) break;
          }
          accounts.push({ index: String(i), email: email || "" });
          if (email) seenEmails.add(email.toLowerCase());
          if (gaiaId) seenGaiaIds.add(gaiaId);
        } catch (_) {
          break;
        }
      }

      if (accounts.length === 0 && pinnedWindows.gemini && pinnedWindows.gemini.tabId) {
        try {
          const resp = await sendMessageWithInjection(pinnedWindows.gemini.tabId, {
            action: "CAPCAP_LIST_MODELS",
            platform: "gemini",
            account_index: "0"
          });
          const email = String((resp && resp.account_email) || "").trim();
          if (email) {
            accounts.push({ index: "0", email });
          }
        } catch (_) {
          // Return an empty account list cleanly when the pinned tab cannot be queried.
        }
      }

      await postResult(task.id, true, JSON.stringify({ accounts }));
      return;
    }

    if (task.type === "cleanup_session") {
      const sessionId = task.session_id;
      if (task.close_owned) {
        closedSessions.add(sessionId);
        // Worker sessions have unique IDs; retain only recent tombstones.
        if (closedSessions.size > 1000) closedSessions.delete(closedSessions.values().next().value);
        for (const execution of activeTasks.values()) {
          if (execution.id !== task.id && execution.sessionId === sessionId) handleCanceledIds([execution.id]);
        }
        await closeIsolatedSession(sessionId);
        await postResult(task.id, true, "cleaned");
        return;
      }

      // If dedicated window exists for this session, remove window and skip old reset logic
      if (sessionId && sessionWindows[sessionId]) {
        const winId = sessionWindows[sessionId];
        const tabId = sessionTabs[sessionId];
        if (currentTask && currentTask.id === task.id) {
          currentTask.tabId = tabId || null;
        }
        delete sessionWindows[sessionId];
        delete sessionWindowSlots[sessionId];
        delete sessionTabs[sessionId];
        try {
          await chrome.windows.remove(winId);
        } catch (e) {
          // Window may already be closed
        }
        await postResult(task.id, true, "cleaned");
        return;
      }

      const isChatGPT = task.platform === "chatgpt";
      const temporaryChat = task.temporary_chat !== false;
      const accountIndex = normalizeAccountIndex(task.account_index);
      const model = String(task.model || "").trim();
      const resetUrl = buildPlatformUrl(task.platform, { temporaryChat, accountIndex, model });
      const tabId = sessionId ? sessionTabs[sessionId] : null;
      if (currentTask && currentTask.id === task.id) {
        currentTask.tabId = tabId || null;
      }

      // Else if the session tab is a pinned tab -> do NOT close it; reset it to a clean chat
      const pinned = pinnedWindows[task.platform];
      const isPinnedTab = tabId && ((pinned && pinned.tabId === tabId) ||
        Object.values(pinnedWindows).some((p) => p && p.tabId === tabId));
      if (isPinnedTab) {
        if (sessionId) {
          delete sessionTabs[sessionId];
        }
        if (isChatGPT) {
          try {
            await chrome.tabs.update(tabId, { url: resetUrl });
          } catch (_) {}
        } else {
          try {
            await sendMessageWithInjection(tabId, { action: "CAPCAP_CLEANUP_CHAT" });
          } catch (e) {
            try {
              await chrome.tabs.update(tabId, { url: resetUrl });
            } catch (_) {}
          }
        }
        await postResult(task.id, true, "cleaned");
        return;
      }

      // Otherwise keep the old logic
      if (temporaryChat && tabId) {
        if (!isChatGPT) {
          // Gemini cleanup: send message to clean up or reset
          try {
            await sendMessageWithInjection(tabId, { action: "CAPCAP_CLEANUP_CHAT" });
          } catch (e) {
            // Reset url to clean view as fallback
            try {
              await chrome.tabs.update(tabId, { url: resetUrl });
            } catch (_) {}
          }
        } else {
          // ChatGPT: Reset to clean temporary chat
          try {
            await chrome.tabs.update(tabId, { url: resetUrl });
          } catch (_) {}
        }
      }

      await postResult(task.id, true, "cleaned");
      return;
    }

    if (task.type === "translate") {
      const temporaryChat = task.temporary_chat !== false;
      const accountIndex = normalizeAccountIndex(task.account_index);
      const model = String(task.model || "").trim();
      const sessionId = task.session_id || "default";

      const runTranslate = async () => {
        if (currentTask.canceled || closedSessions.has(sessionId)) throw new Error("Task canceled before submission");
        const context = task.operation === "summary" ? null : contextSessions[task.platform];
        // Claim synchronously before chrome.tabs.get yields, so two workers
        // cannot take over the same analysis conversation.
        if (context) delete contextSessions[task.platform];
        if (context && context.sessionId !== sessionId && context.temporaryChat === temporaryChat) {
          const contextTabId = sessionTabs[context.sessionId];
          if (contextTabId) {
            try {
              const tab = await chrome.tabs.get(contextTabId);
              const hostname = new URL(tab.url).hostname;
              const matches = task.platform === "chatgpt"
                ? ["chatgpt.com", "chat.openai.com"].includes(hostname)
                : hostname === "gemini.google.com";
              if (matches && (!task.isolated || sessionWindows[context.sessionId])) {
                sessionTabs[sessionId] = contextTabId;
                if (sessionWindows[context.sessionId]) {
                  sessionWindows[sessionId] = sessionWindows[context.sessionId];
                }
                if (Object.prototype.hasOwnProperty.call(sessionWindowSlots, context.sessionId)) {
                  sessionWindowSlots[sessionId] = sessionWindowSlots[context.sessionId];
                }
                delete sessionTabs[context.sessionId];
                delete sessionWindows[context.sessionId];
                delete sessionWindowSlots[context.sessionId];
              }
            } catch (_) {
              // Closed or navigated away: normal creation below will recover.
            }
          }
          delete contextSessions[task.platform];
        }
        const tabId = await getOrCreateTabForPlatform(task.platform, sessionId, temporaryChat, false, !!task.isolated, !!task.reuse_chat, accountIndex, model);
        if (currentTask && currentTask.id === task.id) {
          currentTask.tabId = tabId;
        }
        if (currentTask.canceled || closedSessions.has(sessionId)) throw new Error("Task canceled before submission");

        let needsFreshChat = !!task.new_chat;
        if (task.reuse_chat && !needsFreshChat) {
          const state = await sendMessageWithInjection(tabId, {
            action: "CAPCAP_CHAT_STATE", platform: task.platform, session_id: sessionId,
            shared_prompt: task.shared_prompt, prompt_scope: task.prompt_scope, temporary_chat: temporaryChat
          });
          needsFreshChat = !state?.can_continue;
        }
        if (needsFreshChat) {
          let fresh = await sendMessageWithInjection(tabId, {
            action: "CAPCAP_NEW_CHAT", platform: task.platform, temporary_chat: temporaryChat
          });
          if (!fresh?.success) {
            // If the site's New chat control changed, navigate in the SAME tab.
            // A verified empty chat is required before sending any prompt.
            const url = buildPlatformUrl(task.platform, { temporaryChat, accountIndex, model });
            await chrome.tabs.update(tabId, { url });
            await waitForTabLoad(tabId);
            fresh = await sendMessageWithInjection(tabId, {
              action: "CAPCAP_NEW_CHAT", platform: task.platform, temporary_chat: temporaryChat
            });
          }
          if (!fresh?.success) throw new Error(fresh?.error || "Cannot verify a fresh chat. No prompt was sent.");
          if (currentTask.canceled || closedSessions.has(sessionId)) throw new Error("Task canceled before submission");
        }

        const resp = await sendMessageWithInjection(tabId, {
          action: "CAPCAP_TRANSLATE",
          prompt: task.prompt,
          reuse_chat: !!task.reuse_chat,
          shared_prompt: task.shared_prompt,
          batch_prompt: task.batch_prompt,
          prompt_scope: task.prompt_scope,
          context_updates: task.context_updates,
          platform: task.platform,
          temporary_chat: temporaryChat,
          session_id: sessionId,
          task_id: task.id,
          expected_cues: task.expected_cues || 0,
          json_reply_key: task.json_reply_key,
          model: String(task.model || "").trim()
        });

        if (!resp) {
          throw new Error("No response received from page content script");
        }
        return resp;
      };

      try {
        let response = await runTranslate();
        if (response.success && task.json_reply_key) {
          const hasExpectedJson = text => {
            try {
              const data = JSON.parse(text || "");
              return data !== null && Object.prototype.hasOwnProperty.call(data, task.json_reply_key);
            } catch (_) {
              return false;
            }
          };
          if (!hasExpectedJson(response.text)) {
            // Give the same completed turn one more read before CapCap considers
            // sending a format retry. Keep the original text if re-reading fails.
            try {
              const reread = await sendMessageWithInjection(currentTask.tabId, {
                action: "CAPCAP_READ_REPLY", task_id: task.id, platform: task.platform
              });
              if (reread?.success && hasExpectedJson(reread.text)) {
                response = {
                  ...reread,
                  diagnostics: `json_reread=true initial_chars=${String(response.text || "").length} ${reread.diagnostics || ""}`
                };
              }
            } catch (_) { /* The desktop parser can still read the original response. */ }
          }
        } else if (response.success && task.expected_cues > 0) {
          const ids = [...String(response.text || '').matchAll(/^\s*(\d+)\.\s+/gm)].map(match => Number(match[1]));
          const valid = ids.length === task.expected_cues && ids.every((id, index) => id === index + 1);
          if (!valid) {
            // Read the SAME completed turn once more, without resending a prompt.
            const reread = await sendMessageWithInjection(currentTask.tabId, {
              action: "CAPCAP_READ_REPLY", task_id: task.id, platform: task.platform
            });
            if (!reread?.success) throw new Error(reread?.error || "Cannot re-read completed reply");
            reread.diagnostics = `reread=true initial_chars=${String(response.text || '').length} initial_numbered_lines=${ids.length} expected_cues=${task.expected_cues} ${reread.diagnostics || ''}`;
            response = reread;
          }
        }

        if (currentTask.canceled) return;
        if (!response.success && !task.isolated && currentTask.tabId && sessionWindows[sessionId]) {
          await ensureWindowVisible(sessionWindows[sessionId], { focus: true });
        }
        retainSession = !!task.keep_open && !!response.success;
        if (response.success && task.operation === "context") {
          contextSessions[task.platform] = { sessionId, temporaryChat };
        } else if (task.operation !== "context" && task.operation !== "summary") {
          delete contextSessions[task.platform];
        }
        if (!currentTask.canceled) await postResult(task.id, response.success, response.text, response.error || response.diagnostics);
        return;
      } catch (translateErr) {
        if (!currentTask.canceled && !task.isolated && currentTask.tabId && sessionWindows[sessionId]) {
          await ensureWindowVisible(sessionWindows[sessionId], { focus: true });
        }
        throw translateErr;
      }
    }

    // Unknown task type
    await postResult(task.id, false, "", `Unknown task type: ${task.type}`);
  } catch (err) {
    console.error(`[CapCap Bridge] Error executing task ${task.id}:`, err);
    if (!currentTask.canceled) await postResult(task.id, false, "", err.message || String(err));
  } finally {
    if (task.isolated && (!retainSession || currentTask.canceled || closedSessions.has(task.session_id))) {
      await closeIsolatedSession(task.session_id);
    }
  }
}

async function closeIsolatedSession(sessionId) {
  const winId = sessionWindows[sessionId];
  const tabId = sessionTabs[sessionId];
  delete sessionWindows[sessionId];
  delete sessionWindowSlots[sessionId];
  delete sessionTabs[sessionId];
  try {
    if (winId) await chrome.windows.remove(winId);
    else if (tabId) await chrome.tabs.remove(tabId);
  } catch (_) { /* User may have already closed it. */ }
}

async function executeTask(task) {
  const execution = { id: task.id, sessionId: task.session_id, tabId: null, canceled: false, cancel: null };
  activeTasks.set(task.id, execution);
  let timer;
  const canceled = new Promise((_, reject) => { execution.cancel = reject; });
  const timeoutMs = (Number(task.timeout) || 240) * 1000 + 15000;
  const timeout = new Promise((_, reject) => {
    timer = setTimeout(() => reject(new Error(`Task timed out after ${timeoutMs}ms`)), timeoutMs);
  });
  try {
    await Promise.race([handleTask(task, execution), canceled, timeout]);
  } catch (error) {
    execution.canceled = true;
    if (execution.tabId) {
      await chrome.tabs.sendMessage(execution.tabId, { action: "CAPCAP_ABORT" }).catch(() => {});
    }
    if (task.isolated) await closeIsolatedSession(task.session_id);
    await postResult(task.id, false, "", error.message || String(error));
  } finally {
    clearTimeout(timer);
    activeTasks.delete(task.id);
    if (activeTasks.size === 0) {
      await chrome.storage.local.set({ task_progress: { phase: "idle", at: Date.now() } }).catch(() => {});
    }
  }
}

/**
 * Main polling cycle to fetch tasks and sync state from CapCap
 */
async function pollCycle() {
  if (isPolling || activeTasks.size >= MAX_ACTIVE_TASKS) return;
  isPolling = true;

  try {
    const controller = new AbortController();
    const timeoutId = setTimeout(() => controller.abort(), 2500);

    const response = await fetch(`${BRIDGE_BASE_URL}/poll`, {
      method: "GET",
      signal: controller.signal
    });
    clearTimeout(timeoutId);

    if (response.ok) {
      const data = await response.json();
      await updateStoredStatus(true, data.sync_state || null);

      if (data && Array.isArray(data.canceled_task_ids)) {
        handleCanceledIds(data.canceled_task_ids);
      }

      if (data.has_task && data.task) {
        // Release the poll lock immediately; another poll can fill the second slot.
        void executeTask(data.task).catch(err => console.error("[CapCap Bridge] Task failed:", err));
      }
    } else {
      await updateStoredStatus(false);
    }
  } catch (err) {
    // Network errors occur naturally when CapCap is closed
    await updateStoredStatus(false);
  } finally {
    isPolling = false;
  }
}

/**
 * Start or resume polling loop
 */
function startPolling() {
  if (pollTimerId) clearInterval(pollTimerId);
  pollTimerId = setInterval(pollCycle, POLL_INTERVAL_MS);
  pollCycle();

  if (heartbeatTimerId) clearInterval(heartbeatTimerId);
  heartbeatTimerId = setInterval(heartbeatCycle, HEARTBEAT_INTERVAL_MS);
  heartbeatCycle();
}

// Alarm keep-alive for Manifest V3 Service Worker lifecycle
chrome.alarms.create("capcap_keepalive", { periodInMinutes: 0.5 });
chrome.alarms.onAlarm.addListener((alarm) => {
  if (alarm.name === "capcap_keepalive") {
    startPolling();
  }
});

// Extension lifecycle hooks
chrome.runtime.onInstalled.addListener(() => {
  console.log("[CapCap Bridge] Extension installed/updated.");
  startPolling();
});

chrome.runtime.onStartup.addListener(() => {
  console.log("[CapCap Bridge] Extension starting up.");
  startPolling();
});

// Runtime message listener for popup.js interactions and content script progress
chrome.runtime.onMessage.addListener((request, sender, sendResponse) => {
  if (request && request.type === "CAPCAP_TASK_RESULT" && request.task_id) {
    if (activeTasks.has(request.task_id) || postedTaskIds.has(String(request.task_id))) {
      return false;
    }
    console.warn(`[CapCap Bridge] Recovering orphaned task result for task=${request.task_id}`);
    void postResult(
      request.task_id,
      !!request.success,
      request.text || "",
      request.error || request.diagnostics || ""
    );
    return false;
  }

  if (request && request.type === "CAPCAP_PROGRESS") {
    const execution = [...activeTasks.values()].find(task => task.tabId === sender?.tab?.id);
    if (execution?.canceled) return false;
    const taskId = execution?.id || request.task_id || "";
    if (!taskId) return false;
    if (execution && !execution.canceled) {
      const progressData = {
        phase: request.phase || "idle",
        chars: typeof request.chars === "number" ? request.chars : 0,
        generating: !!request.generating,
        platform: request.platform || null,
        message: request.message || null,
        task_id: execution.id,
        at: Date.now()
      };
      chrome.storage.local.set({ task_progress: progressData }).catch(() => {});
    }
    const phase = request.phase || "idle";
    const now = Date.now();
    const prev = lastProgressForward.get(String(taskId)) || null;
    if (!prev || prev.phase !== phase || (now - prev.at) >= 3000) {
      lastProgressForward.set(String(taskId), { phase, at: now });
      if (lastProgressForward.size > 100) lastProgressForward.delete(lastProgressForward.keys().next().value);
      fetch(`${BRIDGE_BASE_URL}/progress`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          task_id: taskId,
          phase,
          chars: typeof request.chars === "number" ? request.chars : 0,
          generating: !!request.generating,
          complete: typeof request.complete === "boolean" ? request.complete : null,
          streaming: typeof request.streaming === "boolean" ? request.streaming : null,
          reply_count: typeof request.reply_count === "number" ? request.reply_count : null,
          visibility: request.visibility || null,
          lang: request.lang || null,
          message: request.message || null,
          platform: request.platform || null,
        }),
      }).catch(() => {});
    }
    return false;
  }

  if (request.action === "CHECK_TABS") {
    (async () => {
      try {
        const tabs = await chrome.tabs.query({});
        const geminiTab = tabs.find((t) => t.url && t.url.includes("gemini.google.com"));
        const chatgptTab = tabs.find(
          (t) => t.url && (t.url.includes("chatgpt.com") || t.url.includes("chat.openai.com"))
        );
        sendResponse({
          geminiOpen: !!geminiTab,
          chatgptOpen: !!chatgptTab,
          geminiTabId: geminiTab ? geminiTab.id : null,
          chatgptTabId: chatgptTab ? chatgptTab.id : null
        });
      } catch (e) {
        sendResponse({ geminiOpen: false, chatgptOpen: false, error: e.message });
      }
    })();
    return true; // Keep channel open for async response
  }

  if (request.action === "OPEN_TAB") {
    (async () => {
      try {
        const platform = request.platform;
        const temporaryChat = request.temporary_chat !== false;
        const targetUrl = buildPlatformUrl(platform, {
          temporaryChat,
          accountIndex: request.account_index,
          model: request.model
        });

        const tab = await chrome.tabs.create({ url: targetUrl, active: true });
        sendResponse({ success: true, tabId: tab.id });
      } catch (e) {
        sendResponse({ success: false, error: e.message });
      }
    })();
    return true;
  }

  if (request && request.action === "GET_BRIDGE_STATE") {
    (async () => {
      if (!pollTimerId || !heartbeatTimerId) {
        startPolling();
      }
      if (!isPolling && activeTasks.size < MAX_ACTIVE_TASKS) {
        await pollCycle();
      }
      let serverReachable = false;
      let extensionConnected = false;
      try {
        const controller = new AbortController();
        const timeoutId = setTimeout(() => controller.abort(), 1200);
        const res = await fetch(`${BRIDGE_BASE_URL}/status`, {
          method: "GET",
          signal: controller.signal
        });
        clearTimeout(timeoutId);
        if (res && res.ok) {
          serverReachable = true;
          const data = await res.json();
          extensionConnected = !!(data && data.extension_connected === true);
        }
      } catch (e) {
        serverReachable = false;
        extensionConnected = false;
      }
      const activeWindowIds = [...new Set([
        ...Object.values(sessionWindows),
        ...Object.values(pinnedWindows).map((p) => p && p.windowId)
      ].filter(Boolean))];
      sendResponse({
        serverReachable,
        extensionConnected,
        activeTaskCount: activeTasks.size,
        activeWindowIds
      });
    })();
    return true;
  }

  if (request && request.action === "FOCUS_ACTIVE_WINDOWS") {
    (async () => {
      const winIds = [...new Set([
        ...Object.values(sessionWindows),
        ...Object.values(pinnedWindows).map((p) => p && p.windowId)
      ].filter(Boolean))];
      let focusedCount = 0;
      for (const winId of winIds) {
        if (await ensureWindowVisible(winId, { focus: true })) {
          focusedCount++;
        }
      }
      sendResponse({ ok: true, focusedCount });
    })();
    return true;
  }

  if (request && request.action === "TRIGGER_POLL") {
    (async () => {
      try {
        if (!pollTimerId || !heartbeatTimerId) {
          startPolling();
        }
        await pollCycle();
        sendResponse({ success: true });
      } catch (e) {
        sendResponse({ success: false, error: e.message });
      }
    })();
    return true;
  }
});

// Immediately kick off polling upon background script execution
startPolling();
