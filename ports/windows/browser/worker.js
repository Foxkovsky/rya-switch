// activeTab grants access only after a click. Never re-inject on navigation.
chrome.action.onClicked.addListener(async tab => {
  try {
    await chrome.scripting.executeScript({target: {tabId: tab.id}, files: ['content.js']});
  } catch {
    await chrome.action.setBadgeText({tabId: tab.id, text: '!'}).catch(() => {});
  }
});

const sessions = new Map();
chrome.runtime.onConnect.addListener(page => {
  const {tab, frameId, id} = page.sender;
  if (page.name !== 'rya' || id !== chrome.runtime.id || !tab || frameId !== 0 || tab.incognito) {
    page.disconnect();
    return;
  }
  const tabId = tab.id;
  const badge = text => chrome.action.setBadgeText({tabId, text}).catch(() => {});
  const host = chrome.runtime.connectNative('org.ryaswitch.browser');
  sessions.get(tabId)?.('');
  function close(text) {
    if (sessions.get(tabId) !== close) return;
    sessions.delete(tabId);
    badge(text);
    host.disconnect();
    page.disconnect();
  }
  sessions.set(tabId, close);
  badge('…');
  page.onDisconnect.addListener(() => close(''));
  host.onDisconnect.addListener(() => {
    void chrome.runtime.lastError;
    close('!');
  });
  page.onMessage.addListener(request => {
    if (request === '.' || request === '!' || (typeof request === 'string' && /^\?(?:[a-f0-9]{4}){1,256}$/.test(request))) {
      host.postMessage(request);
    }
  });
  host.onMessage.addListener(reply => {
    if (reply === '-') return close('!');
    if (reply === '@') return badge('RЯ');
    page.postMessage(reply);
  });
  host.postMessage('@');
});
