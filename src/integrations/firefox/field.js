// Injected by an explicit activeTab gesture. Never inspect a form or other fields.
(async () => {
    "use strict";
    if (globalThis.layoutSwitcherDisconnect) {
        globalThis.layoutSwitcherDisconnect();
        return false;
    }
    const field = document.activeElement;
    function eligible() {
        return field instanceof HTMLTextAreaElement && field === document.activeElement
            && field.isConnected && !field.disabled && !field.readOnly && document.hasFocus()
            && !document.hidden && !field.closest('[aria-hidden="true"],[inert]')
            && !/(password|passphrase|secret|one-time|otp|token|cc-|off|парол)/i.test(
                [field.name, field.id, field.autocomplete, field.form?.autocomplete,
                 field.placeholder, field.getAttribute("aria-label")].join(" "));
    }
    if (!eligible()) return false;
    const controller = new AbortController();
    const options = {signal: controller.signal, capture: true};
    let version = 0, undo;
    function reset() { ++version; undo = null; }
    function detach() {
        reset();
        controller.abort();
        delete globalThis.layoutSwitcherDisconnect;
        browser.runtime.sendMessage({action: "detach"}).catch(() => {});
    }
    globalThis.layoutSwitcherDisconnect = detach;
    field.addEventListener("blur", detach, options);
    window.addEventListener("blur", event => { if (event.target === window) detach(); }, options);
    window.addEventListener("pagehide", detach, options);
    document.addEventListener("visibilitychange", detach, options);
    field.addEventListener("pointerdown", reset, options);
    field.addEventListener("compositionstart", reset, options);
    const call = (action, request) => browser.runtime.sendMessage({action, request});
    // Capture the exact field before any native round trip.
    const connected = await call("check", {}).catch(() => ({ok: false}));
    if (!connected.ok || !eligible() || controller.signal.aborted) {
        detach();
        return "blocked";
    }
    async function apply(auto, revert) {
        const prior = undo;
        reset();
        if (!eligible() || controller.signal.aborted) return;
        const id = version;
        const a = field.selectionStart, b = field.selectionEnd, dir = field.selectionDirection;
        const before = field.value;
        const valid = () => id === version && eligible() && !controller.signal.aborted
            && field.value === before && field.selectionStart === a && field.selectionEnd === b
            && field.selectionDirection === dir;
        let from, to, result, selection = a !== b;
        if (revert) {
            if (!prior || prior.a !== a || prior.b !== b || prior.dir !== dir
                || before.slice(prior.from, prior.to) !== prior.replacement) return;
            ({from, to} = prior);
            result = {source: prior.layout, layout: prior.source, text: prior.original, epoch: prior.epoch};
        } else {
            if (auto && (selection || before[a-1] !== " ")) return;
            to = b - Number(auto);
            const word = selection ? null : before.slice(Math.max(0, to-129), to).match(/\S+$/u);
            if (!selection && (!word || (before[a] && /\S/u.test(before[a])))) return;
            from = selection ? a : to - word[0].length;
            if (to - from > (selection ? 1024 : 128)) return;
            const text = before.slice(from, to);
            result = await call(auto ? "auto" : selection ? "selection" : "word", {text});
            if (!result.ok || result.text === text || !valid()) return;
        }
        const {layout, source, epoch, text} = result;
        if (field.maxLength >= 0 && before.length + text.length - (to - from) > field.maxLength) return;
        const ready = await call("check", {epoch});
        if (!ready.ok || ready.source !== source || !valid()) return;
        field.setRangeText(text, from, to, "end");
        if (revert) field.setSelectionRange(...prior.caret);
        else if (selection) field.setSelectionRange(from, from + text.length, dir);
        else field.setSelectionRange(from + text.length + Number(auto), from + text.length + Number(auto));
        const caret = [field.selectionStart, field.selectionEnd, field.selectionDirection];
        const sameEdit = () => id === version && eligible() && !controller.signal.aborted
            && field.value === before.slice(0, from) + text + before.slice(to)
            && field.selectionStart === caret[0] && field.selectionEnd === caret[1]
            && field.selectionDirection === caret[2];
        const notify = data => field.dispatchEvent(new InputEvent("input",
            {bubbles: true, inputType: "insertReplacementText", data}));
        notify(text);
        if (!sameEdit()) return;
        const switched = await call("switch", {source, layout, epoch}).catch(() => ({ok: false}));
        if (!sameEdit()) return;
        if (!switched.ok) {
            field.setRangeText(before.slice(from, to), from, from + text.length, "end");
            field.setSelectionRange(a, b, dir);
            notify(before.slice(from, to));
            return;
        }
        if (!revert) {
            undo = {from, to: from + text.length, replacement: text, original: before.slice(from, to),
                    caret: [a,b,dir], a: field.selectionStart, b: field.selectionEnd,
                    dir: field.selectionDirection, source, layout, epoch};
        }
    }
    field.addEventListener("input", event => {
        if (!event.isTrusted) return;
        reset();
        if (!event.isComposing && event.inputType === "insertText" && event.data === " ")
            apply(true, false).catch(reset);
    }, options);
    field.addEventListener("keydown", event => {
        if (!event.isTrusted || event.isComposing) return;
        if (event.ctrlKey && event.altKey && event.shiftKey && !event.metaKey
            && ["KeyJ", "KeyK"].includes(event.code) && eligible()) {
            // The extension does not claim the page's keys while paused or stopped.
            if (!event.repeat) apply(false, event.code === "KeyK").catch(reset);
        } else if (!["Control", "Alt", "Shift"].includes(event.key)) reset();
    }, options);
    return true;
})();
