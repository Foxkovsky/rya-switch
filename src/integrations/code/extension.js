'use strict';

const vscode = require('vscode');
const { execFile } = require('node:child_process');
const path = require('node:path');
const { window, workspace, commands, Position, Range } = vscode;

// Never take the executable or arguments from the document or workspace settings.
const binary = process.env.LAYOUT_SWITCHER_BIN;
const languages = new Set(['EN', 'RU']);

function bridge(action, request = {}) {
    return new Promise(resolve => {
        const child = execFile(binary, ['bridge', 'code', action],
            { timeout: 900, maxBuffer: 32768, encoding: 'utf8' }, (error, stdout) => {
                if (error) return resolve(null);
                try {
                    const reply = JSON.parse(stdout);
                    resolve(reply.ok === true && languages.has(reply.source) &&
                        languages.has(reply.layout) && typeof reply.text === 'string' &&
                        typeof reply.epoch === 'string' ? reply : null);
                } catch {
                    resolve(null);
                }
            });
        child.stdin.on('error', () => resolve(null));
        child.stdin.end(JSON.stringify(request));
    });
}

function active(editor) {
    if (!editor || !window.state.focused || window.activeTextEditor !== editor ||
        editor.selections.length !== 1) return false;
    const doc = editor.document;
    if (doc.isClosed || doc.languageId !== 'plaintext' || doc.uri.scheme !== 'file' ||
        doc.uri.authority) return false;
    const input = window.tabGroups.activeTabGroup.activeTab?.input;
    return input instanceof vscode.TabInputText && input.uri.toString() === doc.uri.toString();
}

// Only inspect a bounded neighbourhood of the cursor. An unchanged delimiter
// stays outside the replacement and outside the undo record.
function word(doc, cursor, automatic, early) {
    const point = column => new Position(cursor.line, column);
    const afterSpace = cursor.character > 0 &&
        doc.getText(new Range(point(cursor.character - 1), cursor)) === ' ';
    if (automatic && afterSpace === early) return;
    const end = cursor.character - Number(afterSpace);
    if (end < 0) return;
    const left = doc.getText(new Range(point(Math.max(0, end - 129)), point(end)));
    const right = doc.getText(new Range(cursor, point(cursor.character + 129)));
    const prefix = left.match(/\S*$/u)[0];
    const suffix = right.match(/^\S*/u)[0];
    if (early && (suffix || !/^[a-zа-я]{6,48}$/u.test(prefix) || /[aeiouyаеиоуыэюя]/u.test(prefix))) return;
    if (afterSpace && suffix) {
        if (automatic || suffix.length > 128) return;
        return new Range(cursor, point(cursor.character + suffix.length));
    }
    if (prefix.length + suffix.length > 128 || (!prefix && !suffix)) return;
    return new Range(point(end - prefix.length), point(end + suffix.length));
}

function activate(context) {
    if (!binary || !path.isAbsolute(binary) || vscode.env.remoteName) return;
    let generation = 0;
    let focus = 0;
    let gap, last, timer;

    function clear() {
        clearTimeout(timer);
        last = gap = undefined;
        generation++;
    }

    function refocus() {
        focus++;
        clear();
    }

    function snapshot(editor, range) {
        const { document, selection } = editor;
        const version = document.version;
        const token = generation;
        const text = document.getText(range);
        return {
            editor, range, text, version,
            matches: () => token === generation && active(editor) &&
                document.version === version && selection.active.isEqual(editor.selection.active) &&
                selection.anchor.isEqual(editor.selection.anchor) &&
                document.getText(range) === text
        };
    }

    async function switchLayout(state, edit) {
        const { epoch, source, layout } = edit;
        if (source !== layout) {
            if (!state.matches()) return false;
            const result = await bridge('switch', { epoch, source, layout });
            if (result?.epoch !== epoch || result.source !== source || result.layout !== layout) return false;
        }
        // Cinnamon activation is asynchronous. A successful request alone
        // does not prove that the selected source actually changed.
        for (let i = 0; i < 8 && state.matches(); i++) {
            const now = await bridge('check');
            if (now?.epoch !== epoch) break;
            if (now.source === layout) return true;
            await new Promise(resolve => setTimeout(resolve, 40));
        }
        return false;
    }

    async function apply(before, edit, undo, early = false) {
        if (!edit || !edit.text || edit.text === before.text || !before.matches()) return;
        const session = await bridge('check');
        if (session?.epoch !== edit.epoch || session.source !== edit.source ||
            !before.matches()) return;
        const { editor, range } = before;
        const { document } = editor;
        const version = document.version;
        const owner = focus;
        const offset = document.offsetAt(range.start);
        const ok = await editor.edit(builder => builder.replace(range, edit.text));
        if (!ok || focus !== owner || !active(editor) || document.version !== version + 1) return;
        const after = snapshot(editor, new Range(range.start, document.positionAt(offset + edit.text.length)));
        if (after.text !== edit.text) return;
        const switched = await switchLayout(after, edit);
        if (!after.matches()) return;
        if (!switched) {
            window.setStatusBarMessage('Layout Switcher · смена раскладки не подтверждена', 4000);
        }
        if (!undo) {
            last = { after, early, epoch: edit.epoch, text: before.text, layout: edit.source,
                source: switched ? edit.layout : edit.source };
            timer = setTimeout(clear, 10000);
        }
    }

    async function convert(editor, automatic, early = false) {
        if (!active(editor)) return;
        const { document, selection } = editor;
        if (automatic && !selection.isEmpty) return;
        const range = selection.isEmpty ? word(document, selection.active, automatic, early) : selection;
        if (!range || document.offsetAt(range.end) - document.offsetAt(range.start) > 1024) return;
        clear();
        const before = snapshot(editor, range);
        const action = early ? 'early' : automatic ? 'auto' : selection.isEmpty ? 'word' : 'selection';
        await apply(before, await bridge(action, { text: before.text }), false, early);
    }

    function safely(task) {
        return task.catch(() => {
            clear();
            window.setStatusBarMessage('Layout Switcher · действие прервано', 3000);
        });
    }

    context.subscriptions.push(
        { dispose: clear },
        window.onDidChangeActiveTextEditor(refocus),
        window.onDidChangeWindowState(refocus),
        workspace.onDidChangeTextDocument(event => {
            const editor = window.activeTextEditor;
            if (event.document !== editor?.document || !event.contentChanges.length) return;
            const previous = last;
            clear();
            if (!active(editor) || event.reason || event.contentChanges.length !== 1) return;
            const change = event.contentChanges[0];
            if (/^[ a-zа-я]$/u.test(change.text) && change.range.isEmpty && editor.selection.isEmpty &&
                change.range.start.isEqual(editor.selection.active)) {
                gap = { editor, version: event.document.version, cursor: change.range.start.translate(0, 1),
                    early: change.text !== ' ' };
                if (!gap.early && previous?.early && previous.after.editor === editor &&
                    previous.after.version + 1 === gap.version && previous.after.range.end.isEqual(change.range.start))
                    gap.previous = previous;
            }
        }),
        window.onDidChangeTextEditorSelection(event => {
            const editor = event.textEditor;
            if (editor !== window.activeTextEditor) return;
            const pending = gap;
            gap = undefined;
            if ((last && !last.after.matches()) || (!pending && event.kind)) clear();
            // The edit notification alone can also mean paste, a formatter
            // or an extension. Require a matching keyboard cursor advance.
            if (pending?.editor === editor && pending.version === editor.document.version &&
                event.kind === vscode.TextEditorSelectionChangeKind.Keyboard &&
                pending.cursor.isEqual(editor.selection.active)) {
                if (pending.previous) {
                    const after = snapshot(editor, pending.previous.after.range);
                    if (after.text === pending.previous.after.text) {
                        last = { ...pending.previous, after, early: false };
                        timer = setTimeout(clear, 10000);
                    }
                } else if (!pending.early) void safely(convert(editor, true));
                else {
                    // A delimiter or another edit supersedes an unfinished word.
                    const token = generation;
                    timer = setTimeout(() => {
                        if (token === generation && pending.version === editor.document.version &&
                            pending.cursor.isEqual(editor.selection.active))
                            void safely(convert(editor, true, true));
                    }, 200);
                }
            }
        }),
        commands.registerCommand('layoutSwitcher.convert', () =>
            safely(convert(window.activeTextEditor, false))),
        commands.registerCommand('layoutSwitcher.undo', () => {
            if (last?.after.matches()) return safely(apply(last.after, last, true));
        })
    );
    return commands.executeCommand('setContext', 'layoutSwitcher.ready', true);
}

module.exports = { activate };
