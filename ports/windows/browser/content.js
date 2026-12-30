(() => {
  // Runs in the extension's isolated world, never in the site's JS context.
  if (globalThis.ryaStop) return globalThis.ryaStop();
  const port = chrome.runtime.connect({name: 'rya'});
  const events = new AbortController();
  const listen = (type, handler) =>
    window.addEventListener(type, handler, {capture: true, signal: events.signal});
  // One ordered port per document. Replies are FIFO. Keep only the newest
  // snapshot, even if a slow dictionary hasn't answered the previous space.
  let pending, expiry;
  let outstanding = 0;
  let editing = false;

  function stop() {
    invalidate();
    outstanding = 0;
    events.abort();
    delete globalThis.ryaStop;
    port.disconnect();
  }
  globalThis.ryaStop = stop;
  port.onDisconnect.addListener(stop);
  listen('pagehide', stop);
  function invalidate() {
    clearTimeout(expiry);
    pending = null;
  }
  for (const event of ['blur', 'focus', 'visibilitychange', 'keydown', 'pointerdown',
                       'compositionstart', 'beforeinput']) listen(event, invalidate);

  function passwordForm(form) {
    return form && Array.from(form.elements).some(field => field.type === 'password');
  }

  function eligible(el) {
    if (!document.hasFocus() || document.visibilityState !== 'visible' ||
        document.activeElement !== el || !el.isConnected ||
        el.closest('[inert], [aria-disabled=true], [aria-readonly=true]') ||
        getComputedStyle(el).webkitTextSecurity !== 'none') return false;
    if (el instanceof HTMLInputElement || el instanceof HTMLTextAreaElement) {
      return (el.type === 'text' || el.type === 'textarea') && !el.readOnly && !el.disabled &&
        !['numeric', 'tel', 'email', 'url'].includes(el.inputMode) &&
        /^(|off|on)$/.test(el.autocomplete) && !passwordForm(el.form);
    }
    return el.isContentEditable && el.hasAttribute('contenteditable') &&
      !el.querySelector('[contenteditable]') && !passwordForm(el.closest('form'));
  }

  // Never span formatting boundaries, edit a selection or move the caret
  // through existing text. Chromium uses NBSP for a trailing space in rich text.
  function snapshot(el) {
    if (!eligible(el)) return;
    if (!el.isContentEditable) {
      if (el.textLength > 256) return;
      if (el.selectionStart !== el.value.length || el.selectionEnd !== el.value.length) return;
      return {el, original: el.value};
    }
    const sel = getSelection();
    const node = sel.anchorNode;
    if (!sel.isCollapsed || node?.nodeType !== Node.TEXT_NODE || !el.contains(node) ||
        sel.anchorOffset !== node.length || node.length > 256) return;
    if (getComputedStyle(node.parentElement).webkitTextSecurity !== 'none' ||
        node.parentElement.closest('[inert], [aria-disabled=true], [aria-readonly=true]')) return;
    return {el, node, original: node.data};
  }

  function same(item) {
    const now = snapshot(item.el);
    return now && now.node === item.node && now.original === item.original;
  }
  listen('selectionchange', () => {
    if (pending && !same(pending)) invalidate();
  });

  listen('input', event => {
    invalidate();
    if (editing || !event.isTrusted || event.isComposing ||
        event.inputType !== 'insertText' || event.data !== ' ') return;
    const item = snapshot(event.target);
    if (!item) return;
    pending = {...item, sent: performance.now()};
    expiry = setTimeout(invalidate, 850);
    outstanding++;
    port.postMessage('.'); // Request consent and foreground checks without text.
  });

  function query(item) {
    const line = item.original.slice(item.original.lastIndexOf('\n') + 1).replace(/\u00a0/g, ' ');
    if (!/\S $/.test(line)) return;
    // Only the last word, optional one-letter prefix and three context words.
    const context = line.match(/(?:\S+[ \t]+){1,5}$/)?.[0];
    if (!context || /[@/\\_]/.test(context)) return;
    let message = '?';
    for (let i = 0; i < context.length; i++) {
      message += context.charCodeAt(i).toString(16).padStart(4, '0');
    }
    pending = {...item, size: context.length};
    outstanding++;
    port.postMessage(message);
  }

  function replace({el, node, original}, replacement) {
    const end = original.length;
    const start = end - replacement.length;
    const sel = getSelection();
    const selected = () => node ?
      sel.anchorNode === node && sel.focusNode === node &&
      sel.anchorOffset === start && sel.focusOffset === end :
      el.selectionStart === start && el.selectionEnd === end;
    const unmodified = () => node ? el.contains(node) && node.data === original : el.value === original;
    try {
      if (node) sel.setBaseAndExtent(node, start, node, end);
      else el.setSelectionRange(start, end);
      if (!eligible(el) || !unmodified() || !selected()) return false;
      // One editor operation. No synthetic keys, clipboard, direct value
      // assignment or fallback after an editor refuses the replacement.
      if (!document.execCommand('insertText', false, replacement)) return false;
      const after = snapshot(el);
      return after?.original.replace(/\u00a0/g, ' ') ===
        original.slice(0, start).replace(/\u00a0/g, ' ') + replacement;
    } finally {
      if (unmodified() && selected()) {
        if (node && document.activeElement === el) sel.collapse(node, end);
        else if (!node) el.setSelectionRange(end, end);
      }
    }
  }

  port.onMessage.addListener(reply => {
    if (!outstanding || --outstanding) return;
    const item = pending;
    pending = null;
    if (!item || performance.now() - item.sent > 850 || !same(item)) return;
    if (reply === '+' && !item.size) return query(item);
    clearTimeout(expiry);
    if (!item.size || typeof reply !== 'string' || reply.length > item.size * 4 ||
        !/^(?:[0-9a-fA-F]{4})+0020$/.test(reply)) return;
    const replacement = reply.match(/..../g).map(s => String.fromCharCode(parseInt(s, 16))).join('');
    editing = true;
    try {
      if (replace(item, replacement) && !events.signal.aborted) port.postMessage('!');
    } finally {
      editing = false;
    }
  });
})();
