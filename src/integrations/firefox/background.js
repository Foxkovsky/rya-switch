"use strict";

const host = "org.layout_switcher.firefox";
async function badge(tabId, text) {
    try {
        await browser.browserAction.setBadgeText({tabId, text});
    } catch { /* Tab closed. */ }
}

browser.browserAction.onClicked.addListener(async tab => {
    if (!tab.active || tab.incognito) return;
    try {
        const [armed] = await browser.tabs.executeScript(tab.id, {file: "field.js", frameId: 0});
        await badge(tab.id, armed === "blocked" ? "!" : armed ? "ON" : "");
    } catch {
        await badge(tab.id, "!");
    }
});

browser.runtime.onMessage.addListener(async (message, sender) => {
    if (sender.id !== browser.runtime.id || sender.frameId !== 0 || !sender.tab || sender.tab.incognito)
        return {ok: false};
    if (message.action === "detach") return badge(sender.tab.id, "");
    if (!sender.tab.active) return {ok: false};
    try {
        // An active tab can belong to a background window.
        if (!(await browser.windows.get(sender.tab.windowId)).focused) return {ok: false};
        return await browser.runtime.sendNativeMessage(host, message);
    } catch {
        await badge(sender.tab.id, "!");
        return {ok: false};
    }
});
