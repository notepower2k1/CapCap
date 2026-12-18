/**
 * CapCap Web AI Translator Bridge - Content Script
 * Automates DOM interaction for ChatGPT (chatgpt.com) and Google Gemini (gemini.google.com)
 */

(function () {
  if (window.__capcapBridgeInjected) {
    return;
  }
  window.__capcapBridgeInjected = true;
  console.log("[CapCap Content] Injected successfully into:", window.location.href);

  // Task abort state
  let abortRequested = false;
  let completedReply = null;
  // Page-local state deliberately disappears on reload/navigation. A desktop
  // session ID alone is not proof that the web conversation still has its rules.
  let translationMemory = null;
  const CAPCAP_BANNER_ID = "capcap-bridge-translation-note";
  let bannerDismissed = false;

  function showCapCapBanner() {
    try {
      if (bannerDismissed || typeof document === "undefined" || !document || !document.documentElement) {
        return;
      }
      if (document.getElementById(CAPCAP_BANNER_ID)) {
        return;
      }
      const host = document.createElement("div");
      host.id = CAPCAP_BANNER_ID;
      host.setAttribute("aria-hidden", "true");
      host.style.cssText = "position: fixed; top: 10px; right: 14px; z-index: 2147483647; max-width: 360px; pointer-events: auto;";

      const root = host.attachShadow ? host.attachShadow({ mode: "open" }) : host;
      const card = document.createElement("div");
      card.style.cssText = 'background: rgba(11, 15, 25, 0.94); color: #f1f5f9; border: 1px solid #38bdf8; border-radius: 10px; padding: 8px 10px; box-shadow: 0 6px 20px rgba(0, 0, 0, 0.35); display: flex; align-items: flex-start; gap: 8px; font: 500 12px/1.4 -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif;';

      const textSpan = document.createElement("span");
      textSpan.textContent = "⚡ CapCap đang dịch — Giữ cửa sổ này hiển thị (không thu nhỏ hoặc che kín hoàn toàn) để dịch nhanh và ổn định nhất.";

      const closeBtn = document.createElement("button");
      closeBtn.type = "button";
      closeBtn.textContent = "×";
      closeBtn.setAttribute("aria-label", "Đóng thông báo");
      closeBtn.style.cssText = "background: transparent; border: none; color: #94a3b8; cursor: pointer; font-size: 16px; line-height: 1; padding: 0 2px; flex-shrink: 0;";
      closeBtn.addEventListener("click", () => {
        bannerDismissed = true;
        host.remove();
      });

      card.appendChild(textSpan);
      card.appendChild(closeBtn);
      root.appendChild(card);
      document.documentElement.appendChild(host);
    } catch (_) {}
  }

  function hideCapCapBanner() {
    try {
      document.getElementById(CAPCAP_BANNER_ID)?.remove();
    } catch (_) {}
  }

  // Helper: Report progress back to background service for popup/debugging visibility
  function reportProgress(phase, details = {}) {
    try {
      if (typeof chrome !== "undefined" && chrome.runtime && chrome.runtime.sendMessage) {
        Promise.resolve(chrome.runtime.sendMessage({
          type: "CAPCAP_PROGRESS",
          phase,
          chars: typeof details.chars === "number" ? details.chars : 0,
          generating: !!details.generating,
          platform: details.platform || null,
          message: details.message || null,
          task_id: details.task_id || null,
          complete: typeof details.complete === "boolean" ? details.complete : null,
          streaming: typeof details.streaming === "boolean" ? details.streaming : null,
          reply_count: typeof details.reply_count === "number" ? details.reply_count : null,
          visibility: details.visibility || null,
          url: details.url || null,
          lang: details.lang || null
        })).catch(() => {});
      }
    } catch (_) {
      // Never throw from progress reporting
    }
  }

  // Helper: Sleep
  const sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms));

  function isVisibleElement(el) {
    return !!el && !el.closest('[hidden], [aria-hidden="true"]') &&
      (el.offsetWidth > 0 || el.offsetHeight > 0 || el.getClientRects().length > 0);
  }

  const STREAMING_SELECTOR = '[aria-busy="true"], [data-is-streaming="true"], [data-message-status="in_progress"], [data-talvt-turn-state="in_progress"], .result-streaming, .streaming';
  const REPLY_ACTION_SELECTOR = [
    'button[data-testid="copy-turn-action-button"]', 'button[data-test-id="copy-button"]',
    '[data-test-id="copy-button"] button',
    'copy-button', 'copy-button button',
    'message-actions button',
    'thumb-up-button', 'thumb-down-button',
    'button[data-testid="good-response-turn-action-button"]',
    'button[data-test-id="good-response-button"]', 'button[data-test-id="bad-response-button"]', 'button[data-test-id="more-menu-button"]',
    'mat-icon[fonticon="content_copy"]', 'mat-icon[data-mat-icon-name="content_copy"]',
    'mat-icon[fonticon="thumb_up"]', 'mat-icon[data-mat-icon-name="thumb_up"]',
    'button[aria-label*="Copy" i]', 'button[aria-label*="Sao chép" i]',
    'button[aria-label*="Good response" i]', 'button[aria-label*="Bad response" i]',
    'button[aria-label*="Read aloud" i]', 'button[aria-label*="Đọc to" i]',
    'button[aria-label*="Phản hồi hay" i]', 'button[aria-label*="Phản hồi không hay" i]',
    'button[aria-label*="Câu trả lời hay" i]', 'button[aria-label*="Câu trả lời không hay" i]'
  ].join(', ');

  function hasActiveStreaming(reply, turn) {
    if (!reply || !turn) return false;
    if (reply.matches(STREAMING_SELECTOR) || turn.matches(STREAMING_SELECTOR)) return true;
    return Array.from(turn.querySelectorAll(STREAMING_SELECTOR)).some(isVisibleElement);
  }

  function isNodeStreaming(node) {
    if (!node) return false;
    if (node.matches(STREAMING_SELECTOR) || node.closest(STREAMING_SELECTOR)) return true;
    return Array.from(node.querySelectorAll(STREAMING_SELECTOR)).some(isVisibleElement);
  }

  // Only inspect the latest answer's own turn. Never use controls belonging to
  // an earlier answer as proof that the current answer has finished.
  function replyHasFinished(reply, turn) {
    if (!reply || !turn || hasActiveStreaming(reply, turn)) return false;
    return Array.from(turn.querySelectorAll(REPLY_ACTION_SELECTOR)).some(isVisibleElement);
  }

  function ownReplyHasFinished(reply, replies, userSelector) {
    if (!reply || reply.closest(STREAMING_SELECTOR)) return false;
    // New renderers put action controls beside the message, outside its text
    // wrapper. Walk outward, stopping before another turn or a user prompt.
    for (let scope = reply; scope && scope !== document.body; scope = scope.parentElement) {
      if (replies.some(other => other !== reply && scope.contains(other)) ||
          scope.querySelector(userSelector)) return false;
      if (replyHasFinished(reply, scope)) return true;
    }
    return false;
  }

  // Helper: Escape HTML
  function escapeHtml(str) {
    return str
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;")
      .replace(/'/g, "&#039;");
  }

  // Helper: Wait for any element matching selectors
  async function waitForElement(selectors, timeoutMs = 15000) {
    const startTime = Date.now();
    while (Date.now() - startTime < timeoutMs) {
      if (abortRequested) {
        return null;
      }
      for (const sel of selectors) {
        const el = document.querySelector(sel);
        if (el && (el.offsetWidth > 0 || el.offsetHeight > 0 || el.getClientRects().length > 0)) {
          return el;
        }
      }
      await sleep(200);
    }
    return null;
  }

  // Helper: Clean response text
  function cleanResponseText(rawText) {
    if (!rawText) return "";
    let text = rawText.trim();
    // Remove Gemini or ChatGPT disclaimer footers if included
    // Usually innerText of message-content / markdown only has the response
    return text;
  }

  function extractJsonCode(el, key) {
    if (!el || !key) return "";
    for (const block of el.querySelectorAll('pre, code, [data-d-component="code"], [data-d-component="code-block"]')) {
      const cleaned = block.cloneNode(true);
      cleaned.querySelectorAll('button, [data-line-number], [aria-hidden="true"]').forEach(node => node.remove());
      for (const value of [block.textContent, cleaned.textContent]) {
        const text = (value || "").trim();
        try {
          const data = JSON.parse(text);
          if (data && !Array.isArray(data) && Object.prototype.hasOwnProperty.call(data, key)) {
            return text;
          }
        } catch (_) { /* Streaming code or an unrelated code example. */ }
      }
    }
    return "";
  }

  // Helper: Extract text from response container preserving list numbering
  function extractTextWithListNumbers(el) {
    if (!el) return "";
    const clone = el.cloneNode(true);

    // Remove UI noise elements (icons, feedback buttons, action menus, hidden elements, Gemini thoughts/chrome)
    const noise = clone.querySelectorAll(
      "button, mat-icon, .actions-container, .response-feedback, [aria-hidden='true'], [hidden], .cdk-visually-hidden, .sr-only, .visually-hidden, model-thoughts, .thoughts-container, response-container-header, response-container-footer, .response-header, .response-footer, message-actions, tts-control"
    );
    noise.forEach((n) => n.remove());

    // Process every <ol> in document order with running fallback counter
    let fallbackCounter = 1;
    const olList = clone.tagName === "OL" ? [clone] : Array.from(clone.querySelectorAll("ol"));
    for (const ol of olList) {
      if (!ol.parentNode && clone !== ol) continue;

      const startAttr = ol.getAttribute("start");
      const parsedStart = startAttr ? parseInt(startAttr, 10) : NaN;
      const startNum = Number.isInteger(parsedStart) ? parsedStart : fallbackCounter;

      const lis = Array.from(ol.children).filter((c) => c.tagName === "LI");
      const liLines = lis.map((li, idx) => {
        const n = startNum + idx;
        const text = (li.textContent || "").replace(/\s+/g, " ").trim();
        return `${n}. ${text}`;
      });

      if (lis.length > 0) {
        fallbackCounter = startNum + lis.length;
      }

      const replacement = document.createTextNode("\n" + liLines.join("\n") + "\n");
      if (ol.parentNode) {
        ol.parentNode.replaceChild(replacement, ol);
      } else {
        return liLines.join("\n").trim();
      }
    }

    // Manual block-aware text extraction
    function walk(node) {
      if (!node) return "";
      if (node.nodeType === 3 /* Node.TEXT_NODE */) {
        return node.nodeValue || "";
      }
      if (node.nodeType !== 1 /* Node.ELEMENT_NODE */) {
        return "";
      }
      const tag = node.tagName.toUpperCase();
      if (tag === "SCRIPT" || tag === "STYLE") {
        return "";
      }
      if (tag === "BR") {
        return "\n";
      }

      let text = "";
      for (let child = node.firstChild; child; child = child.nextSibling) {
        text += walk(child);
      }

      if (tag === "LI") {
        return text.trim() + "\n";
      }
      const isBlock = /^(P|DIV|H[1-6]|BLOCKQUOTE|PRE|TR|UL|TABLE|SECTION|ARTICLE|HEADER|FOOTER)$/.test(tag);
      if (isBlock) {
        return "\n" + text + "\n";
      }
      return text;
    }

    const raw = walk(clone);
    const lines = raw.split("\n").map((l) => l.trimEnd());
    const cleaned = [];
    let prevEmpty = false;
    for (const line of lines) {
      const isEmpty = line.trim().length === 0;
      if (isEmpty) {
        if (!prevEmpty && cleaned.length > 0) {
          cleaned.push("");
        }
        prevEmpty = true;
      } else {
        cleaned.push(line);
        prevEmpty = false;
      }
    }

    return cleaned.join("\n").trim();
  }

  // Helper: Insert prompt text into composer preserving newlines
  async function insertPromptText(composer, prompt, useEditorInput = false) {
    // Focus and clear composer
    composer.focus();
    await sleep(100);

    if (composer.tagName === "TEXTAREA") {
      composer.value = "";
      composer.dispatchEvent(new Event("input", { bubbles: true }));
    } else {
      try {
        // Scope selection to this editor. Document-wide selectAll can select
        // the conversation when another popup steals focus during the await.
        composer.focus();
        const selection = window.getSelection();
        const range = document.createRange();
        range.selectNodeContents(composer);
        selection.removeAllRanges();
        selection.addRange(range);
        document.execCommand("delete", false, null);
      } catch (e) {
        // ignore
      }
      composer.innerHTML = "";
    }

    // Let ChatGPT's editor process an actual editing operation before falling
    // back to DOM assignment, which can leave its internal document empty.
    if (useEditorInput && composer.isContentEditable) {
      try {
        composer.focus();
        const selection = window.getSelection();
        const range = document.createRange();
        range.selectNodeContents(composer);
        selection.removeAllRanges();
        selection.addRange(range);
        document.execCommand("insertText", false, prompt);
        await sleep(300);
        const normalize = value => String(value || '').replace(/\s+/g, ' ').trim();
        if (normalize(composer.innerText) === normalize(prompt)) return;
      } catch (_) {
        // Older editors may only support the paste fallback below.
      }
    }

    // Try synthetic paste first to preserve newlines in rich editors (ProseMirror / Quill)
    try {
      const dt = new DataTransfer();
      dt.setData("text/plain", prompt);
      composer.dispatchEvent(new ClipboardEvent("paste", { clipboardData: dt, bubbles: true, cancelable: true }));
    } catch (e) {
      // ignore
    }

    await sleep(300);

    const currentText = (composer.tagName === "TEXTAREA" ? composer.value : composer.innerText) || "";
    const promptLenNoNl = prompt.replace(/[\r\n]+/g, "").length;

    // Fallback if composer text is still empty or clearly shorter than 80% of prompt length without newlines
    if (!currentText || currentText.trim().length === 0 || currentText.length < promptLenNoNl * 0.8) {
      if (composer.tagName === "TEXTAREA") {
        composer.value = prompt;
      } else {
        const lines = prompt.split(/\r?\n/);
        const html = lines
          .map((line) => {
            if (line.length === 0 || line.trim().length === 0) {
              return "<p><br></p>";
            }
            return `<p>${escapeHtml(line)}</p>`;
          })
          .join("");
        composer.innerHTML = html;
      }
    }

    // Always dispatch input/change events for state synchronization
    composer.dispatchEvent(
      new InputEvent("input", { bubbles: true, cancelable: true, inputType: "insertText", data: prompt })
    );
    composer.dispatchEvent(new Event("input", { bubbles: true }));
    composer.dispatchEvent(new Event("change", { bubbles: true }));

    await sleep(350);
  }

  /**
   * Wait for a new answer AND positive completion UI on that answer's turn.
   * Timeouts only reject: elapsed time or a pause in text never means success.
   */
  async function waitForReplyComplete({
    getLatestText,
    isGenerating,
    isComplete,
    getLatestNode,
    initialNode = null,
    getCount,
    initialCount,
    initialText = "",
    platformName = "AI",
    platform = "ai",
    taskId = "",
    expectedCues = 0,
    jsonReplyKey = "",
    isStreaming = null,
    stableFallbackMs = 15000,
    matchedFallbackMs = 5000
  }) {
    const startTime = Date.now();
    let lastProgressReportAt = 0;
    let lastText = "";
    let lastTextChangedAt = 0;
    const MAX_TOTAL_TIMEOUT_MS = 600000;  // 10 minutes max total

    function looksCompleteByContract(text) {
      if (jsonReplyKey) {
        try {
          const data = JSON.parse(text);
          return !!(data && !Array.isArray(data) && Object.prototype.hasOwnProperty.call(data, jsonReplyKey));
        } catch (_) {
          return false;
        }
      }
      if (expectedCues > 0) {
        const ids = [...String(text || "").matchAll(/^\s*(\d+)\.\s+/gm)].map(m => Number(m[1]));
        return ids.length === expectedCues && ids.every((id, idx) => id === idx + 1);
      }
      return false;
    }

    let observer = null;
    let timerId = null;

    try {
      return await new Promise((resolve, reject) => {
        let isSettled = false;

        function done(fn, arg) {
          if (isSettled) return;
          isSettled = true;
          if (timerId) {
            clearInterval(timerId);
            timerId = null;
          }
          if (observer) {
            try { observer.disconnect(); } catch (_) {}
            observer = null;
          }
          fn(arg);
        }

        function check() {
          if (isSettled) return;

          if (abortRequested) {
            done(reject, new Error("Đã hủy bởi CapCap."));
            return;
          }

          const now = Date.now();

          // Safeguard against a broken page. This never accepts partial output.
          if (now - startTime > MAX_TOTAL_TIMEOUT_MS) {
            done(reject, new Error(`Quá thời gian chờ phản hồi từ ${platformName} (Timeout 600s).`));
            return;
          }

          // 2. Generation & stability checks
          let count, text, generating, complete, node;
          try {
            count = getCount ? getCount() : 0;
            text = (getLatestText ? getLatestText() : "") || "";
            generating = isGenerating ? isGenerating() : false;
            complete = isComplete ? isComplete() : false;
            node = getLatestNode ? getLatestNode() : null;
          } catch (error) {
            // Exceptions inside an observer/timer otherwise leave this promise
            // pending forever, with no error returned to the desktop.
            done(reject, new Error(`Cannot read ${platformName} reply: ${error.message || error}`));
            return;
          }

          const streaming = isStreaming ? !!isStreaming() : (node ? isNodeStreaming(node) : false);

          // Progress report: phase "waiting_reply", throttled to at most once per second
          if (now - lastProgressReportAt >= 1000) {
            lastProgressReportAt = now;
            reportProgress("waiting_reply", {
              task_id: taskId,
              platform,
              chars: text.length,
              generating: !!generating,
              complete: !!complete,
              streaming,
              reply_count: count,
              visibility: document.visibilityState,
              url: location.href,
              lang: document.documentElement?.lang || ""
            });
          }

          // SPA renderers can replace/reuse a message container without
          // increasing its count. Compare with the response BEFORE sending.
          if (count > initialCount || (node && node !== initialNode) || (text.trim() && text !== initialText)) {
            const trimmed = text.trim();
            if (trimmed && trimmed !== lastText) {
              lastText = trimmed;
              lastTextChangedAt = now;
            }
            if (!generating && complete && trimmed.length > 0) {
              console.log(`[CapCap Content] ${platformName} response received successfully (length: ${text.length})`);
              reportProgress("reply_received", {
                task_id: taskId,
                platform,
                chars: text.length,
                complete: true,
                streaming: false,
                reply_count: count,
                visibility: document.visibilityState,
                url: location.href
              });
              done(resolve, cleanResponseText(text));
              return;
            }
            const requiredStableMs = looksCompleteByContract(trimmed) ? matchedFallbackMs : stableFallbackMs;
            if (!generating && !streaming && trimmed.length > 0 && lastTextChangedAt > 0 && (now - lastTextChangedAt) >= requiredStableMs) {
              console.warn(`[CapCap Content] ${platformName} resolved via stable-text fallback (length: ${text.length}, stableMs: ${now - lastTextChangedAt})`);
              reportProgress("reply_received", {
                task_id: taskId,
                platform,
                chars: text.length,
                complete: false,
                streaming: false,
                reply_count: count,
                visibility: document.visibilityState,
                url: location.href,
                message: `stable_fallback:${now - lastTextChangedAt}ms`
              });
              done(resolve, cleanResponseText(text));
              return;
            }
          }
        }

        // Attach MutationObserver for immediate re-check (not throttled by Chrome in background tabs)
        if (typeof MutationObserver !== "undefined" && document.body) {
          try {
            observer = new MutationObserver(() => {
              check();
            });
            observer.observe(document.body, {
              childList: true,
              subtree: true,
              characterData: true,
              attributes: true,
              attributeFilter: ['class', 'aria-busy', 'aria-hidden', 'hidden', 'disabled', 'data-is-streaming', 'data-message-status', 'data-talvt-turn-state']
            });
          } catch (e) {
            console.warn("[CapCap Content] Failed to attach MutationObserver:", e);
          }
        }

        // Fallback timer polling at 500ms
        timerId = setInterval(check, 500);

        // Initial check
        check();
      });
    } finally {
      if (observer) {
        try { observer.disconnect(); } catch (_) {}
        observer = null;
      }
      if (timerId) {
        clearInterval(timerId);
        timerId = null;
      }
    }
  }

  // ==========================================
  // ChatGPT Automation
  // ==========================================
  const ChatGPT = {
    composerSelectors: [
      "#prompt-textarea",
      "div#prompt-textarea[contenteditable='true']",
      "div.ProseMirror[contenteditable='true']",
      "textarea[data-id='root']",
      "div[contenteditable='true'][tabindex='0']",
      "textarea"
    ],

    sendButtonSelectors: [
      'button#composer-submit-button',
      'button[data-testid="send-button"]',
      'button[data-testid="composer-send-button"]',
      'button[aria-label*="Send" i]',
      'button[aria-label*="Gửi" i]'
    ],

    stopButtonSelectors: [
      'button[data-testid="composer-stop-button"]',
      'button[data-testid="stop-button"]',
      'button[aria-label*="Stop" i]',
      'button[aria-label*="Dừng" i]'
    ],

    assistantSelectors: [
      '[data-markdown-text-style="assistant-message"]',
      '[data-dil-response]',
      '[data-message-author-role="assistant"]',
      '[data-turn="assistant"]',
      'article[data-testid^="conversation-turn-"]:has([data-message-author-role="assistant"])',
      'div.agent-turn'
    ],

    isGenerating() {
      for (const sel of this.stopButtonSelectors) {
        if (Array.from(document.querySelectorAll(sel)).some(isVisibleElement)) {
          return true;
        }
      }
      return false;
    },

    getAssistantMessages() {
      // Query all supported layouts together in document order. Older turns
      // can retain role attributes while the newest turn uses an agent wrapper.
      const messages = Array.from(document.querySelectorAll(this.assistantSelectors.join(", ")));
      // Keep one outer container per turn, rather than counting both an article
      // and its nested assistant message as separate replies.
      return messages.filter((message) => !messages.some((other) =>
        other !== message && other.contains(message)
      ));
    },

    getAssistantText(el, jsonReplyKey = "") {
      if (!el) return "";
      const json = extractJsonCode(el, jsonReplyKey);
      if (json) return json;
      const blocks = Array.from(el.querySelectorAll('[data-dil-response], .markdown, .prose, div.whitespace-pre-wrap'));
      const roots = blocks.filter((block) => !blocks.some((other) =>
        other !== block && other.contains(block)
      ));
      // ChatGPT may split an answer across several markdown containers. Reading
      // only querySelector's first match can return an empty streaming shell.
      const text = roots.map(extractTextWithListNumbers).filter(Boolean).join("\n\n");
      return text || extractTextWithListNumbers(el);
    },

    latestReply() {
      return Array.from(this.getAssistantMessages()).at(-1) || null;
    },

    isReplyComplete() {
      const reply = this.latestReply();
      return ownReplyHasFinished(reply, this.getAssistantMessages(),
        '[data-message-author-role="user"], [data-markdown-text-style="user-message"], [data-turn="user"]');
    },

    async submitPrompt(composer) {
      const userCount = () => document.querySelectorAll('[data-message-author-role="user"], [data-markdown-text-style="user-message"], [data-turn="user"]').length;
      const initialUserCount = userCount();
      const initialAssistantCount = this.getAssistantMessages().length;
      const initialReply = this.latestReply();
      const initialReplyText = this.getAssistantText(initialReply);
      const draft = (composer.value || composer.innerText || "").trim();
      const readyDeadline = Date.now() + 15000;
      let button = null;
      while (Date.now() < readyDeadline) {
        if (abortRequested) throw new Error("ChatGPT submission canceled by CapCap.");
        const scope = composer.closest("form") || document;
        const selectors = [...this.sendButtonSelectors, ...(scope !== document ? ['button[type="submit"]'] : [])];
        button = selectors.flatMap((sel) => Array.from(scope.querySelectorAll(sel))).find((btn) =>
          (btn.offsetWidth > 0 || btn.offsetHeight > 0 || btn.getClientRects().length > 0) &&
          !btn.disabled && btn.getAttribute("aria-disabled") !== "true"
        );
        if (button) break;
        await sleep(200);
      }
      if (!button) {
        const editor = document.querySelector('#prompt-textarea') || composer;
        const chars = (editor.value || editor.innerText || '').length;
        throw new Error(`ChatGPT send button is unavailable or disabled. editor_chars=${chars}, generating=${this.isGenerating()}, visibility=${document.visibilityState}. Check the chat window and try again.`);
      }

      button.click();
      // A click is not proof of submission. Wait for the page to accept the
      // message; never retry a click here, which could submit a duplicate.
      const acceptedDeadline = Date.now() + 60000;
      while (Date.now() < acceptedDeadline) {
        if (abortRequested) throw new Error("ChatGPT submission canceled by CapCap.");
        const reply = this.latestReply();
        const currentDraft = document.querySelector('#prompt-textarea') || composer;
        if (userCount() > initialUserCount || this.isGenerating() ||
            this.getAssistantMessages().length > initialAssistantCount ||
            (reply && (reply !== initialReply || this.getAssistantText(reply) !== initialReplyText)) ||
            (draft && !(currentDraft.value || currentDraft.innerText || "").trim())) return;
        await sleep(200);
      }
      throw new Error("ChatGPT did not accept the prompt after clicking Send. Check the chat window and try again.");
    },

    async typeAndSend(prompt, platform = "chatgpt", jsonReplyKey = "", options = {}) {
      if (abortRequested) {
        throw new Error("Đã hủy bởi CapCap.");
      }
      const composer = await waitForElement(this.composerSelectors, 15000);
      if (abortRequested) {
        throw new Error("Đã hủy bởi CapCap.");
      }
      if (!composer) {
        const pageHint = ` (trang hiện tại: ${document.title || location.href}) - có thể cần đăng nhập hoặc xác minh Cloudflare trong cửa sổ này.`;
        throw new Error(`Không tìm thấy ô nhập câu lệnh ChatGPT (Composer textarea).${pageHint}`);
      }

      // Record count before sending
      const initialMessages = this.getAssistantMessages();
      const initialAssistantCount = initialMessages.length;
      const initialAssistantText = initialMessages.length
        ? this.getAssistantText(initialMessages[initialMessages.length - 1], jsonReplyKey) : "";

      // Check abort before inserting text
      if (abortRequested) {
        throw new Error("Đã hủy bởi CapCap.");
      }

      const taskId = options.taskId || "";
      const expectedCues = Number(options.expectedCues || 0);

      // Phase: "typing" before inserting prompt
      reportProgress("typing", { task_id: taskId, platform, chars: prompt.length });

      // Insert prompt text preserving newlines
      await insertPromptText(composer, prompt, true);

      // Check abort right before sending
      if (abortRequested) {
        throw new Error("Đã hủy bởi CapCap.");
      }

      await this.submitPrompt(composer);

      // Phase: "sent" after clicking send / Enter
      reportProgress("sent", { task_id: taskId, platform, chars: 0 });

      console.log("[CapCap Content] ChatGPT prompt submitted, waiting for response...");

      return await waitForReplyComplete({
        getCount: () => this.getAssistantMessages().length,
        initialCount: initialAssistantCount,
        initialText: initialAssistantText,
        initialNode: initialMessages[initialMessages.length - 1] || null,
        getLatestNode: () => this.latestReply(),
        isComplete: () => this.isReplyComplete(),
        getLatestText: () => {
          const msgs = this.getAssistantMessages();
          return msgs.length > 0 ? this.getAssistantText(msgs[msgs.length - 1], jsonReplyKey) : "";
        },
        isGenerating: () => this.isGenerating(),
        platformName: "ChatGPT",
        platform: platform,
        taskId,
        expectedCues,
        jsonReplyKey
      });
    }
  };

  // ==========================================
  // Google Gemini Automation
  // ==========================================
  const Gemini = {
    composerSelectors: [
      "rich-textarea .ql-editor",
      "rich-textarea div[contenteditable='true']",
      "div.ql-editor[contenteditable='true']",
      "div[contenteditable='true'][role='textbox']",
      "rich-textarea",
      "div[aria-label*='prompt' i]",
      "div[aria-label*='nhập' i]"
    ],

    sendButtonSelectors: [
      "button.send-button",
      "button[data-test-id='send-button']",
      "button[aria-label*='Send' i]",
      "button[aria-label*='Gửi' i]",
      "button.send-button-container"
    ],

    stopButtonSelectors: [
      "button[aria-label*='Stop' i]",
      "button[aria-label*='Dừng' i]",
      "button[aria-label*='Ngừng tạo' i]",
      "button[aria-label*='Stop response' i]",
      "button[data-test-id='stop-button']",
      ".stop-generating-button",
      ".is-generating"
    ],

    responseSelectors: [
      "message-content",
      "model-response",
      ".model-response-text",
      "div[data-test-id='model-response']",
      ".response-container"
    ],

    isGenerating() {
      for (const sel of this.stopButtonSelectors) {
        if (Array.from(document.querySelectorAll(sel)).some(isVisibleElement)) {
          return true;
        }
      }
      return false;
    },

    getResponses() {
      const turns = document.querySelectorAll('model-response');
      if (turns.length) return turns;
      const responses = Array.from(document.querySelectorAll('message-content, .model-response-text, div[data-test-id="model-response"]'));
      return responses.filter(el => !responses.some(other => other !== el && other.contains(el)));
    },

    getResponseText(el, jsonReplyKey = "") {
      if (!el) return "";
      const json = extractJsonCode(el, jsonReplyKey);
      if (json) return json;
      const blocks = Array.from(el.querySelectorAll('message-content, .model-response-text, .markdown'));
      const roots = blocks.filter((block) => !blocks.some((other) =>
        other !== block && other.contains(block)
      ));
      const text = roots.map(extractTextWithListNumbers).filter(Boolean).join("\n\n");
      return text || extractTextWithListNumbers(el);
    },

    latestReply() {
      return Array.from(this.getResponses()).at(-1) || null;
    },

    isReplyComplete() {
      const reply = this.latestReply();
      return ownReplyHasFinished(reply, Array.from(this.getResponses()), 'user-query');
    },

    temporaryChatButtons() {
      return Array.from(document.querySelectorAll('button, [role="button"]')).filter((button) =>
        /temporary chat|cuộc trò chuyện tạm thời/i.test(button.getAttribute("aria-label") || "")
      );
    },

    isTemporaryChat() {
      // Gemini places the entry button inside main even in normal chats.
      // Its icon alone is NOT evidence that temporary mode is active.
      // These active-state classes persist after the welcome card disappears.
      if (document.querySelector('chat-window.is-temporary-chat, .temp-chat-button.temp-chat-on')) return true;
      if (this.temporaryChatButtons().some((button) =>
        button.getAttribute("aria-pressed") === "true" || button.getAttribute("aria-checked") === "true"
      )) return true;
      return false;
    },

    async ensureTemporaryChat(timeoutMs = 15000) {
      const deadline = Date.now() + timeoutMs;
      let clicked = false;
      while (Date.now() < deadline) {
        if (abortRequested) throw new Error("Gemini temporary chat setup canceled.");
        if (this.isTemporaryChat()) return;
        if (!clicked) {
          const button = this.temporaryChatButtons().find((button) =>
            !button.disabled && button.getAttribute("aria-disabled") !== "true" &&
            (button.offsetWidth > 0 || button.offsetHeight > 0 || button.getClientRects().length > 0)
          );
          if (button) {
            button.click();
            clicked = true;
          }
        }
        await sleep(200);
      }
      throw new Error("Cannot verify Gemini Temporary Chat. No prompt was sent. Enable Temporary Chat in Gemini or turn off Temporary Chat in CapCap to use saved chats.");
    },

    async cleanupChat() {
      try {
        // Try clicking "New chat" button
        const newChatSelectors = [
          'button[aria-label*="New chat" i]',
          'button[aria-label*="Cuộc trò chuyện mới" i]',
          'a[href="/app"]',
          '.new-conversation-button'
        ];
        for (const sel of newChatSelectors) {
          const btn = document.querySelector(sel);
          if (btn) {
            btn.click();
            await sleep(500);
            return true;
          }
        }
        // Fallback: reload app
        window.location.href = "https://gemini.google.com/app";
        return true;
      } catch (err) {
        console.warn("[CapCap Content] Gemini cleanup error:", err);
        return false;
      }
    },

    async typeAndSend(prompt, platform = "gemini", temporaryChat = false, jsonReplyKey = "", options = {}) {
      if (abortRequested) {
        throw new Error("Đã hủy bởi CapCap.");
      }
      if (temporaryChat) await this.ensureTemporaryChat();
      const composer = await waitForElement(this.composerSelectors, 15000);
      if (abortRequested) {
        throw new Error("Đã hủy bởi CapCap.");
      }
      if (!composer) {
        const pageHint = ` (trang hiện tại: ${document.title || location.href}) - có thể cần đăng nhập hoặc xác minh Cloudflare trong cửa sổ này.`;
        throw new Error(`Không tìm thấy ô nhập câu lệnh Google Gemini (Composer).${pageHint}`);
      }

      // Record count before sending
      const initialResponses = this.getResponses();
      const initialResponseCount = initialResponses.length;
      const initialResponseText = initialResponses.length
        ? this.getResponseText(initialResponses[initialResponses.length - 1], jsonReplyKey) : "";

      // Check abort before inserting text
      if (abortRequested) {
        throw new Error("Đã hủy bởi CapCap.");
      }

      const taskId = options.taskId || "";
      const expectedCues = Number(options.expectedCues || 0);

      // Phase: "typing" before inserting prompt
      reportProgress("typing", { task_id: taskId, platform, chars: prompt.length });

      // Insert prompt text preserving newlines
      await insertPromptText(composer, prompt);

      // Check abort right before sending
      if (abortRequested) {
        throw new Error("Đã hủy bởi CapCap.");
      }

      // Find and click send button
      let sent = false;
      for (const sel of this.sendButtonSelectors) {
        const btn = document.querySelector(sel);
        if (btn && !btn.disabled && btn.getAttribute("aria-disabled") !== "true") {
          btn.click();
          sent = true;
          break;
        }
      }

      // Fallback: send Enter keydown
      if (!sent) {
        const enterEvent = new KeyboardEvent("keydown", {
          key: "Enter",
          code: "Enter",
          keyCode: 13,
          which: 13,
          bubbles: true,
          cancelable: true
        });
        composer.dispatchEvent(enterEvent);
      }

      // Phase: "sent" after clicking send / Enter
      reportProgress("sent", { task_id: taskId, platform, chars: 0 });

      console.log("[CapCap Content] Gemini prompt submitted, waiting for response...");

      return await waitForReplyComplete({
        getCount: () => this.getResponses().length,
        initialCount: initialResponseCount,
        initialText: initialResponseText,
        initialNode: initialResponses[initialResponses.length - 1] || null,
        getLatestNode: () => this.latestReply(),
        isComplete: () => this.isReplyComplete(),
        getLatestText: () => {
          const resps = this.getResponses();
          return resps.length > 0 ? this.getResponseText(resps[resps.length - 1], jsonReplyKey) : "";
        },
        isGenerating: () => this.isGenerating(),
        platformName: "Google Gemini",
        platform: platform,
        taskId,
        expectedCues,
        jsonReplyKey
      });
    }
  };

  // ==========================================
  // Message Listener from Background Service
  // ==========================================
  async function startFreshChat(platform, temporaryChat) {
    const isGPT = platform === "chatgpt";
    const api = isGPT ? ChatGPT : Gemini;
    const replies = () => isGPT ? api.getAssistantMessages() : api.getResponses();
    const userSelector = isGPT
      ? '[data-message-author-role="user"], [data-markdown-text-style="user-message"], [data-turn="user"]'
      : 'user-query';
    const empty = () => replies().length === 0 && !document.querySelector(userSelector);
    if (!empty()) {
      const selectors = isGPT
        ? ['button[data-testid="create-new-chat-button"]', 'a[data-testid="create-new-chat-button"]', 'button[aria-label*="New chat" i]', 'a[href="/"]', 'a[href="/?temporary-chat=true"]']
        : ['button[aria-label*="New chat" i]', 'button[aria-label*="Cuộc trò chuyện mới" i]', 'a[href="/app"]', '.new-conversation-button'];
      const button = selectors.flatMap(sel => [...document.querySelectorAll(sel)]).find(el =>
        isVisibleElement(el) && !el.disabled && el.getAttribute('aria-disabled') !== 'true');
      if (!button) throw new Error("New chat control unavailable.");
      button.click();
    }
    const deadline = Date.now() + 15000;
    while (Date.now() < deadline) {
      if (abortRequested) throw new Error("Fresh chat setup canceled.");
      const composer = api.composerSelectors.map(sel => document.querySelector(sel)).find(isVisibleElement);
      if (empty() && composer) {
        if (temporaryChat) {
          if (isGPT) {
            if (new URL(location.href).searchParams.get('temporary-chat') !== 'true') {
              throw new Error("Temporary Chat URL must be restored before sending.");
            }
          } else {
            await Gemini.ensureTemporaryChat();
          }
        }
        if (empty()) return;
      }
      await sleep(200);
    }
    throw new Error("Cannot verify empty chat. No prompt was sent.");
  }

  function canContinueTranslation(request) {
    if (!translationMemory || translationMemory.sessionId !== request.session_id ||
        translationMemory.promptScope !== request.prompt_scope ||
        translationMemory.platform !== request.platform ||
        translationMemory.sharedPrompt !== request.shared_prompt ||
        translationMemory.temporaryChat !== (request.temporary_chat !== false) ||
        translationMemory.url !== location.href) return false;
    const api = request.platform === 'chatgpt' ? ChatGPT : Gemini;
    const node = api.latestReply();
    return !!node && node.isConnected && node === translationMemory.node &&
      node.textContent === translationMemory.replyText && !api.isGenerating() &&
      (request.platform === 'chatgpt' || request.temporary_chat === false || Gemini.isTemporaryChat());
  }

  chrome.runtime.onMessage.addListener((request, sender, sendResponse) => {
    if (request.action === "CAPCAP_CHAT_STATE") {
      sendResponse({ can_continue: canContinueTranslation(request) });
      return false;
    }
    if (request.action === "CAPCAP_READ_REPLY") {
      const api = request.platform === 'chatgpt' ? ChatGPT : Gemini;
      const node = api.latestReply();
      if (!completedReply || completedReply.taskId !== request.task_id || completedReply.node !== node ||
          api.isGenerating() || !api.isReplyComplete()) {
        sendResponse({ success: false, error: `Cannot re-read same completed turn. visibility=${document.visibilityState}` });
      } else {
        const key = completedReply.jsonReplyKey;
        const text = request.platform === 'chatgpt' ? api.getAssistantText(node, key) : api.getResponseText(node, key);
        sendResponse({ success: true, text, diagnostics: `visibility=${document.visibilityState} focused=${document.hasFocus()} generating=false same_turn=true` });
      }
      return false;
    }
    if (request.action === "CAPCAP_NEW_CHAT") {
      abortRequested = false;
      translationMemory = null;
      completedReply = null;
      showCapCapBanner();
      (async () => {
        try {
          await startFreshChat(request.platform, request.temporary_chat !== false);
          sendResponse({ success: true });
        } catch (error) {
          sendResponse({ success: false, error: error.message });
        }
      })();
      return true;
    }
    console.log("[CapCap Content] Message received:", request.action);

    if (request.action === "CAPCAP_ABORT") {
      abortRequested = true;
      translationMemory = null;
      hideCapCapBanner();
      sendResponse({ ok: true });
      return false;
    }

    if (request.action === "PING") {
      sendResponse({ status: "ok", url: window.location.href });
      return false;
    }

    if (request.action === "CAPCAP_CLEANUP_CHAT") {
      translationMemory = null;
      completedReply = null;
      hideCapCapBanner();
      (async () => {
        try {
          if (window.location.hostname.includes("gemini.google.com")) {
            await Gemini.cleanupChat();
          }
          sendResponse({ success: true });
        } catch (e) {
          sendResponse({ success: false, error: e.message });
        }
      })();
      return true;
    }

    if (request.action === "CAPCAP_TRANSLATE") {
      abortRequested = false;
      completedReply = null;
      showCapCapBanner();
      const reuseEnabled = request.reuse_chat && typeof request.shared_prompt === 'string' &&
        typeof request.batch_prompt === 'string' && !!request.session_id;
      const continuing = reuseEnabled && canContinueTranslation(request);
      const updates = Array.isArray(request.context_updates) ? request.context_updates : [];
      const missing = updates.filter(item => item.version > (continuing ? translationMemory.contextVersion || 0 : 0));
      const additions = missing.map(item => item.text).join('\n');
      const prompt = continuing ? (additions ? `### Approved context additions\n${additions}\n\n${request.batch_prompt}` : request.batch_prompt) : request.prompt;
      translationMemory = null;
      const isChatGPT =
        request.platform === "chatgpt" ||
        window.location.hostname.includes("chatgpt.com") ||
        window.location.hostname.includes("chat.openai.com");
      const platform = isChatGPT ? "chatgpt" : "gemini";
      const jsonReplyKey = request.json_reply_key || "";

      const dispatchBackupResult = (payload) => {
        try {
          if (request.task_id && typeof chrome !== "undefined" && chrome.runtime && chrome.runtime.sendMessage) {
            Promise.resolve(chrome.runtime.sendMessage({
              type: "CAPCAP_TASK_RESULT",
              task_id: request.task_id,
              platform,
              ...payload
            })).catch(() => {});
          }
        } catch (_) {}
      };

      (async () => {
        try {
          const sendOptions = {
            taskId: request.task_id || "",
            expectedCues: Number(request.expected_cues || 0)
          };
          let resultText = "";
          if (isChatGPT) {
            resultText = await ChatGPT.typeAndSend(prompt, platform, jsonReplyKey, sendOptions);
          } else {
            resultText = await Gemini.typeAndSend(prompt, platform, request.temporary_chat !== false, jsonReplyKey, sendOptions);
          }

          if (abortRequested) throw new Error("Translation canceled.");
          completedReply = { taskId: request.task_id, node: isChatGPT ? ChatGPT.latestReply() : Gemini.latestReply(), jsonReplyKey };
          if (reuseEnabled && resultText) {
            translationMemory = {
              sessionId: request.session_id, platform, sharedPrompt: request.shared_prompt,
              promptScope: request.prompt_scope,
              contextVersion: updates.reduce((version, item) => Math.max(version, item.version), 0),
              temporaryChat: request.temporary_chat !== false, node: completedReply.node,
              replyText: completedReply.node?.textContent, url: location.href
            };
          }
          const payload = {
            success: true,
            text: resultText,
            diagnostics: `visibility=${document.visibilityState} focused=${document.hasFocus()} generating=false prompt_mode=${continuing ? 'continuation' : 'full'} prompt_chars=${String(prompt || '').length} saved_prompt_chars=${continuing ? request.shared_prompt.length : 0}`
          };
          sendResponse(payload);
          dispatchBackupResult(payload);
        } catch (err) {
          console.error("[CapCap Content] Translation error:", err);
          reportProgress("error", {
            task_id: request.task_id || "",
            platform,
            message: err.message || String(err)
          });
          const payload = { success: false, error: err.message || String(err) };
          sendResponse(payload);
          dispatchBackupResult(payload);
        }
      })();
      return true; // Keep asynchronous sendResponse channel open
    }
  });
})();
