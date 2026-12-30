// Run with Node 20+ and a Chromium binary. All fields are synthetic and local.
// Use real browser edits, undo and tab focus, with deterministic native replies.
import assert from 'node:assert/strict';
import {spawn} from 'node:child_process';
import {once} from 'node:events';
import {mkdtempSync, readFileSync, rmSync} from 'node:fs';
import {tmpdir} from 'node:os';
import {join} from 'node:path';

const content = readFileSync(new URL('./browser/content.js', import.meta.url), 'utf8');
const profile = mkdtempSync(join(tmpdir(), 'rya-browser-'));
const chrome = spawn(process.argv[2] || 'chromium', [
  '--headless=new', '--remote-debugging-pipe', '--disable-background-networking',
  '--disable-sync', '--disable-component-update', '--no-first-run', '--disable-gpu',
  '--disable-default-apps', '--no-default-browser-check', '--password-store=basic',
  '--host-resolver-rules=MAP * ~NOTFOUND', '--user-data-dir=' + profile, 'about:blank'
], {stdio: ['ignore', 'ignore', 'inherit', 'pipe', 'pipe']});
const exited = once(chrome, 'close');
let sessionId, seq = 0, buffer = '';
const pending = new Map();
chrome.stdio[4].setEncoding('utf8');
chrome.stdio[4].on('data', data => {
  buffer += data;
  for (let end; (end = buffer.indexOf('\0')) >= 0;) {
    const message = JSON.parse(buffer.slice(0, end));
    buffer = buffer.slice(end + 1);
    pending.get(message.id)?.(message);
    pending.delete(message.id);
  }
});
function send(method, params = {}) {
  const id = ++seq;
  return new Promise((resolve, reject) => {
    const timeout = setTimeout(() => reject(Error(method + ' timeout')), 8000);
    pending.set(id, message => {
      clearTimeout(timeout);
      if (message.error) reject(Error(message.error.message));
      else resolve(message.result);
    });
    chrome.stdio[3].write(JSON.stringify({id, method, params, sessionId}) + '\0');
  });
}
async function inspect(expression) {
  const response = await send('Runtime.evaluate', {expression, returnByValue: true});
  if (response.exceptionDetails) throw Error(response.exceptionDetails.exception?.description);
  return response.result.value;
}
async function key(key, modifiers = 0) {
  const common = {key, modifiers, windowsVirtualKeyCode: key.toUpperCase().charCodeAt(0)};
  const down = modifiers ? {type: 'rawKeyDown'} : {type: 'keyDown', text: key};
  await send('Input.dispatchKeyEvent', {...common, ...down});
  await send('Input.dispatchKeyEvent', {...common, type: 'keyUp'});
}

function setup(kind, mode) {
  globalThis.ryaStop?.();
  document.body.innerHTML = '<input id="source"><input id="target" value="untouched">';
  if (kind === 'textarea') document.querySelector('#source').outerHTML = '<textarea id="source"></textarea>';
  if (kind === 'rich') {
    document.querySelector('#source').outerHTML = '<div id="source" contenteditable><b>start&nbsp;</b></div>';
  }
  const el = document.querySelector('#source');
  const other = document.querySelector('#target');
  if (mode === 'mask') el.querySelector('b').style.webkitTextSecurity = 'disc';
  if (mode === 'login') {
    el.insertAdjacentHTML('afterend', '<form id="login"></form><input type="password" form="login">');
    el.setAttribute('form', 'login');
  }
  if (kind === 'password') el.type = 'password';
  if (kind === 'otp') el.autocomplete = 'one-time-code';
  el.focus();
  if (kind === 'rich') getSelection().collapse(el.querySelector('b').firstChild, 6);
  const read = () => (el.value ?? el.textContent).replace(/\u00a0/g, ' ');
  const replies = [];
  let receive, ack = 0, undo = 0;
  const edits = [];
  globalThis.chrome ??= {};
  chrome.runtime = {connect: () => ({
    onMessage: {addListener(callback) { receive = callback; }},
    onDisconnect: {addListener() {}}, disconnect() {},
    postMessage(q) {
      if (q === '.') { replies.push(mode === 'off' ? '-' : '+'); return; }
      if (mode === 'off') throw Error('Text sent without permission');
      if (q === '!') { ack++; return; }
      const text = q.slice(1).match(/..../g).map(x => String.fromCharCode(parseInt(x, 16))).join('');
      const word = text.endsWith('ghbdtn ') ? 'привет ' : text.endsWith('f nen ') ? 'а тут ' : '';
      replies.push(Array.from(word, ch => ch.charCodeAt(0).toString(16).padStart(4, '0')).join(''));
    }
  })};
  el.addEventListener('input', event => {
    if (event.inputType === 'historyUndo') undo++;
    if (read().includes('п')) {
      edits.push(read());
      if (mode === 'late') other.focus();
    }
    if (mode === 'early' && read().endsWith(' ')) other.focus();
  });
  globalThis.respond = () => { while (replies.length) receive(replies.shift()); };
  globalThis.state = () => ({
    text: read(), ack, undo, edits, queued: replies.length, other: other.value,
    collapsed: kind === 'rich' ? getSelection().isCollapsed : el.selectionStart === el.selectionEnd,
    formatted: kind !== 'rich' || !!el.querySelector('b')?.textContent.includes('start')
  });
}

let total = 0;
async function scenario(kind, mode, switchTab) {
  await inspect('(' + setup + ')("' + kind + '","' + mode + '")');
  await inspect(content);
  const phrase = mode === 'fast' ? 'f nen ' : 'ghbdtn ';
  const original = (kind === 'rich' ? 'start ' : '') + phrase;
  for (const ch of phrase) await key(ch);
  if (mode === 'typing') await key('z');
  if (mode === 'blur') await inspect('target.focus(); source.focus()');
  if (mode === 'tab') await switchTab();
  if (mode === 'readonly') await inspect('source.readOnly = true');
  if (mode === 'stop') await inspect('ryaStop()');
  if (mode === 'selection') await inspect('source.setSelectionRange(1, 3)');
  const protectedInput = ['password', 'otp'].includes(kind) || ['login', 'mask'].includes(mode);
  if (protectedInput) assert.equal((await inspect('state()')).queued, 0);
  const result = await inspect('respond(); state()');
  const edit = !protectedInput && ['normal', 'fast', 'late'].includes(mode);
  const expected = edit ? original.replace(phrase, mode === 'fast' ? 'а тут ' : 'привет ') :
    original + (mode === 'typing' ? 'z' : '');
  assert.equal(result.text, expected, kind + ' ' + mode);
  assert.equal(result.other, 'untouched');
  assert.equal(result.collapsed, mode !== 'selection');
  assert.equal(result.formatted, true);
  assert.equal(result.ack, Number(edit && mode !== 'late'));
  assert.deepEqual(result.edits, edit && mode !== 'fast' ? [expected] : []);
  if (edit) {
    await inspect('source.focus()');
    await key('z', 2);
    const undone = await inspect('state()');
    assert.equal(undone.text, original);
    assert.equal(undone.undo, 1);
  }
  console.log('ok', ++total, kind, mode);
}
try {
  console.log((await send('Browser.getVersion')).product);
  const make = async () => {
    const {targetId} = await send('Target.createTarget', {url: 'about:blank'});
    return (await send('Target.attachToTarget', {targetId, flatten: true})).sessionId;
  };
  const second = await make();
  sessionId = await make();
  await send('Page.bringToFront');
  async function switchTab() {
    const first = sessionId;
    sessionId = second;
    await send('Page.bringToFront');
    sessionId = first;
    assert.equal(await inspect('document.hasFocus()'), false);
    await send('Page.bringToFront');
  }
  for (const kind of ['input', 'textarea', 'rich']) {
    for (const mode of ['normal', 'fast', 'early', 'late', 'blur', 'typing', 'tab', 'stop']) {
      await scenario(kind, mode, switchTab);
    }
  }
  await scenario('rich', 'mask');
  for (const mode of ['selection', 'readonly', 'off', 'login']) await scenario('input', mode);
  for (const kind of ['password', 'otp']) await scenario(kind, 'normal');
} finally {
  sessionId = undefined;
  await send('Browser.close').catch(() => chrome.kill());
  await exited;
  rmSync(profile, {recursive: true, force: true, maxRetries: 3});
}
