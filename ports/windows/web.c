// Chromium Native Messaging host. The extension owns the edit and undo.
// Never poll document text, inject keys, or print diagnostics on these pipes.
#define _WIN32_WINNT 0x0A00
#define WIN32_LEAN_AND_MEAN
#include "web.h"
#include "auto.h"
#include "rya.h"
#include "spell.h"
#include <string.h>
#include <wchar.h>

#define ORIGIN L"chrome-extension://omjgelfcnoikbjkkcgmpkphfhaglkmmi/"
enum { LIMIT = 256, MAX_FRAME = 3 + LIMIT * 4, ACK_MS = 1000, RU = 0x0419 };

typedef struct {
    HWND app, window, focus;
    DWORD_PTR epoch;
    DWORD pid, tid;
    HKL layout, target;
} Context;

static BOOL browser_process(DWORD pid) {
    HANDLE process = OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, FALSE, pid);
    if (!process) return FALSE;
    WCHAR path[1024];
    DWORD size = ARRAYSIZE(path);
    BOOL ok = QueryFullProcessImageNameW(process, 0, path, &size);
    CloseHandle(process);
    if (!ok) return FALSE;
    const WCHAR *name = wcsrchr(path, L'\\');
    return name && (!_wcsicmp(name, L"\\chrome.exe") || !_wcsicmp(name, L"\\msedge.exe") ||
                    !_wcsicmp(name, L"\\chromium.exe"));
}

static BOOL permission(Context *ctx) {
    HWND app = FindWindowW(RYA_WINDOW_CLASS, NULL);
    DWORD_PTR epoch = 0;
    if (!app || !SendMessageTimeoutW(app, WM_RYA_WEB_STATE, 0, 0,
            SMTO_ABORTIFHUNG | SMTO_BLOCK | SMTO_ERRORONEXIT, 45, &epoch) || !epoch)
        return FALSE;
    ctx->app = app;
    ctx->epoch = epoch;
    return TRUE;
}

static BOOL context(Context *ctx) {
    if (!permission(ctx)) return FALSE;
    HWND window = GetForegroundWindow();
    DWORD pid = 0, tid = window ? GetWindowThreadProcessId(window, &pid) : 0;
    WCHAR cls[64];
    GUITHREADINFO info = {0};
    info.cbSize = sizeof(info);
    if (!tid || !RealGetWindowClassW(window, cls, ARRAYSIZE(cls)) ||
        wcscmp(cls, L"Chrome_WidgetWin_1") || !browser_process(pid) ||
        !GetGUIThreadInfo(tid, &info) || info.hwndActive != window || !info.hwndFocus ||
        info.hwndCapture || info.flags & (GUI_INMENUMODE | GUI_INMOVESIZE | GUI_POPUPMENUMODE) ||
        GetWindowThreadProcessId(info.hwndFocus, NULL) != tid ||
        GetAncestor(info.hwndFocus, GA_ROOT) != window ||
        !IsWindowVisible(info.hwndFocus) || !IsWindowEnabled(info.hwndFocus)) return FALSE;
    HKL layout = GetKeyboardLayout(tid);
    HKL target = rya_standard_layout(layout) ? rya_opposite(layout) : NULL;
    if (!target || GetForegroundWindow() != window) return FALSE;
    *ctx = (Context){ctx->app, window, info.hwndFocus, ctx->epoch, pid, tid, layout, target};
    return TRUE;
}

static BOOL current(const Context *before, ULONGLONG start) {
    Context now;
    return before->target && GetTickCount64() - start < ACK_MS && context(&now) &&
           before->app == now.app && before->epoch == now.epoch &&
           before->window == now.window && before->focus == now.focus &&
           before->pid == now.pid && before->tid == now.tid &&
           before->layout == now.layout && before->target == now.target &&
           GetTickCount64() - start < ACK_MS;
}

// Native Messaging uses little-endian uint32 byte counts on Windows.
// Pipe reads can split even the length prefix. No CRT newline translation.
static BOOL transfer(HANDLE pipe, void *data, DWORD size, BOOL writing) {
    BYTE *cursor = data;
    while (size) {
        DWORD done = 0;
        BOOL ok = writing ? WriteFile(pipe, cursor, size, &done, NULL)
                          : ReadFile(pipe, cursor, size, &done, NULL);
        if (!ok || !done) return FALSE;
        cursor += done;
        size -= done;
    }
    return TRUE;
}

// Accept only a JSON string containing '?' plus literal UTF-16 hex quartets.
static size_t decode(const char *frame, DWORD size, uint16_t *text) {
    if (size < 7 || size > MAX_FRAME || (size - 3) % 4 ||
        frame[0] != '"' || frame[1] != '?' || frame[size - 1] != '"') return 0;
    size_t n = (size - 3) / 4;
    for (size_t i = 0; i < n; ++i) {
        unsigned unit = 0;
        for (size_t j = 0; j < 4; ++j) {
            char c = frame[2 + 4*i + j];
            unit <<= 4;
            if (c >= '0' && c <= '9') unit |= c - '0';
            else if (c >= 'a' && c <= 'f') unit |= c - 'a' + 10;
            else if (c >= 'A' && c <= 'F') unit |= c - 'A' + 10;
            else return 0;
        }
        if (!unit) return 0;
        text[i] = (uint16_t)unit;
    }
    return text[n - 1] == ' ' ? n : 0;
}

static DWORD encode(char *frame, const uint16_t *text, size_t count) {
    static const char digits[] = "0123456789abcdef";
    DWORD size = 0;
    frame[size++] = '"';
    for (size_t i = 0; i < count; ++i)
        for (int shift = 12; shift >= 0; shift -= 4)
            frame[size++] = digits[(text[i] >> shift) & 15];
    frame[size++] = '"';
    return size;
}

static BOOL serve(HANDLE in, HANDLE out) {
    Context session = {0}, authorized = {0}, pending = {0};
    ULONGLONG start = 0;
    char frame[MAX_FRAME];
    uint16_t text[LIMIT];
    DWORD size;
    BOOL ok = TRUE;
    while (transfer(in, &size, sizeof(size), FALSE)) {
        if (!size || size > MAX_FRAME || !transfer(in, frame, size, FALSE)) {
            ok = FALSE;
            break;
        }
        if (size == 3 && !memcmp(frame, "\"!\"", 3)) {
            // Only a successful edit gets an acknowledgement. Consume it once.
            if (current(&pending, start))
                SendMessageTimeoutW(pending.focus, WM_INPUTLANGCHANGEREQUEST, 0,
                    (LPARAM)pending.target, SMTO_ABORTIFHUNG | SMTO_BLOCK | SMTO_ERRORONEXIT,
                    45, NULL);
            pending = (Context){0};
            continue;
        }
        pending = (Context){0};
        // A tab needs a live desktop grant. Every edit additionally requires
        // a fresh foreground check before the extension can send any text.
        if (size == 3 && (!memcmp(frame, "\"@\"", 3) || !memcmp(frame, "\".\"", 3))) {
            authorized = (Context){0};
            start = GetTickCount64();
            if (frame[1] == '@') {
                if (!permission(&session)) frame[1] = '-';
            } else if (context(&authorized) && authorized.app == session.app &&
                       authorized.epoch == session.epoch) {
                frame[1] = '+';
            } else {
                // A background tab or unsupported HKL only cancels this word.
                // Keep the connection while the user's original grant is live.
                frame[1] = session.epoch && authorized.app == session.app &&
                           authorized.epoch == session.epoch ? '.' : '-';
                authorized = (Context){0};
            }
            if (!transfer(out, &size, sizeof(size), TRUE) || !transfer(out, frame, size, TRUE))
                return FALSE;
            if (frame[1] == '-') break;
            continue;
        }
        size_t n = decode(frame, size, text);
        size_t width = 0;
        if (n && current(&authorized, start)) {
            width = rya_auto_utf16(text, n, LOWORD((UINT_PTR)authorized.layout) == RU, spell_known);
            if (width && width <= n && current(&authorized, start)) pending = authorized;
            else width = 0;
        }
        authorized = (Context){0};
        size = encode(frame, text + (n - width), width);
        SecureZeroMemory(text, sizeof(text));
        ok = transfer(out, &size, sizeof(size), TRUE) && transfer(out, frame, size, TRUE);
        SecureZeroMemory(frame, sizeof(frame));
        if (!ok) break;
    }
    SecureZeroMemory(frame, sizeof(frame));
    return ok;
}

static int self_test(void) {
    static const char query[] = "\"?0078002000670068006200640074006E0020\"";
    static const char expected[] = "\"043f044004380432043504420020\"";
    char frame[MAX_FRAME];
    uint16_t text[LIMIT];
    size_t n = decode(query, sizeof(query) - 1, text);
    if (n != 9 || rya_auto_utf16(text, n, 0, NULL) != 7 ||
        encode(frame, text + n - 7, 7) != sizeof(expected) - 1 ||
        memcmp(frame, expected, sizeof(expected) - 1)) return 1;
    if (decode("\"?00q00020\"", 11, text) || decode("\"?00000020\"", 11, text) ||
        decode("\"?0041\"", 7, text) || decode(query, sizeof(query) - 2, text) ||
        encode(frame, text, 0) != 2 || memcmp(frame, "\"\"", 2)) return 2;
    frame[0] = '"';
    frame[1] = '?';
    for (size_t i = 0; i < LIMIT; ++i) memcpy(frame + 2 + i*4, "0020", 4);
    frame[MAX_FRAME - 1] = '"';
    if (decode(frame, MAX_FRAME, text) != LIMIT || decode(frame, MAX_FRAME + 1, text)) return 3;
    return 0;
}

int wmain(int argc, wchar_t **argv) {
    if (argc == 2 && !wcscmp(argv[1], L"--self-test")) return self_test();
    if (argc < 2 || wcscmp(argv[1], ORIGIN)) return 1;
    HANDLE in = GetStdHandle(STD_INPUT_HANDLE), out = GetStdHandle(STD_OUTPUT_HANDLE);
    if (GetFileType(in) != FILE_TYPE_PIPE || GetFileType(out) != FILE_TYPE_PIPE) return 1;
    if (!rya_start()) return 1;
    BOOL ok = serve(in, out);
    rya_stop();
    return ok ? 0 : 1;
}
