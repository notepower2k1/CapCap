/**
 * CapCap Web AI Bridge - Minimal Popup Script
 * Queries MV3 background service worker for bridge state and active windows.
 */

let statusInterval = null;

const statusDot = document.getElementById("statusDot");
const statusText = document.getElementById("statusText");
const statusDetail = document.getElementById("statusDetail");
const activeRow = document.getElementById("activeRow");
const activeInfo = document.getElementById("activeInfo");
const btnFocusWindow = document.getElementById("btnFocusWindow");
const btnReconnect = document.getElementById("btnReconnect");

function renderBridgeState(state) {
  const serverReachable = !!(state && state.serverReachable);
  const extensionConnected = !!(state && state.extensionConnected);

  if (serverReachable && extensionConnected) {
    statusDot.className = "dot connected";
    statusText.textContent = "Đã kết nối CapCap";
    statusText.style.color = "#10b981";
    statusDetail.textContent = "Cầu nối sẵn sàng nhận lệnh dịch.";
  } else if (serverReachable && !extensionConnected) {
    statusDot.className = "dot syncing";
    statusText.textContent = "Đang đồng bộ cầu nối...";
    statusText.style.color = "#f59e0b";
    statusDetail.textContent = "CapCap đang mở, đang đánh thức extension...";
    chrome.runtime.sendMessage({ action: "TRIGGER_POLL" }, () => {
      void chrome.runtime.lastError;
    });
  } else {
    statusDot.className = "dot disconnected";
    statusText.textContent = "Chưa kết nối CapCap";
    statusText.style.color = "#94a3b8";
    statusDetail.textContent = "Hãy mở phần mềm CapCap để bắt đầu.";
  }

  const windowCount = state && Array.isArray(state.activeWindowIds) ? state.activeWindowIds.length : 0;
  const taskCount = state && typeof state.activeTaskCount === "number" ? state.activeTaskCount : 0;

  if (windowCount > 0 || taskCount > 0) {
    const count = windowCount || taskCount || 0;
    activeInfo.textContent = `Đang chạy: ${count} cửa sổ dịch`;
    activeRow.style.display = "flex";
  } else {
    activeRow.style.display = "none";
  }
}

function refreshBridgeState() {
  chrome.runtime.sendMessage({ action: "GET_BRIDGE_STATE" }, (response) => {
    if (chrome.runtime.lastError || !response) {
      renderBridgeState({
        serverReachable: false,
        extensionConnected: false,
        activeTaskCount: 0,
        activeWindowIds: []
      });
      return;
    }
    renderBridgeState(response);
  });
}

btnReconnect.addEventListener("click", () => {
  chrome.runtime.sendMessage({ action: "TRIGGER_POLL" }, () => {
    void chrome.runtime.lastError;
    refreshBridgeState();
  });
});

btnFocusWindow.addEventListener("click", () => {
  chrome.runtime.sendMessage({ action: "FOCUS_ACTIVE_WINDOWS" }, () => {
    void chrome.runtime.lastError;
  });
});

refreshBridgeState();
statusInterval = setInterval(refreshBridgeState, 2000);

window.addEventListener("unload", () => {
  if (statusInterval) {
    clearInterval(statusInterval);
    statusInterval = null;
  }
});
