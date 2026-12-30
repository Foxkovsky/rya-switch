// Opt-in Windows adapter. Only standard Unicode text controls are writable.
// Poll focus and positions, never keyboard events. Retain no document content.
#define _WIN32_WINNT 0x0A00
#define WIN32_LEAN_AND_MEAN
#include "auto.h"
#include "spell.h"
#include "rya.h"
#include <objbase.h>
#include <limits.h>
#include <wchar.h>

enum { US = 0x0409, RU = 0x0419, LIMIT = 256 };

typedef struct {
    HWND root, field;
    DWORD pid, tid, caret, length;
    HKL layout;
} Position;

static Position previous;
static BOOL running, busy, com_ready;
static unsigned generation;

static BOOL message(HWND field, UINT code, WPARAM w, LPARAM l, LRESULT *out) {
    DWORD_PTR value = 0;
    if (!SendMessageTimeoutW(field, code, w, l,
                             SMTO_ABORTIFHUNG | SMTO_BLOCK | SMTO_ERRORONEXIT, 45, &value))
        return FALSE;
    if (out) *out = (LRESULT)value;
    return TRUE;
}

static BOOL same_field(const Position *a, const Position *b) {
    return a->field == b->field && a->root == b->root &&
           a->pid == b->pid && a->tid == b->tid && a->layout == b->layout;
}

// Exact physical US and Russian PC profiles only. The IME API can also
// report a regular TSF keyboard as an IME, including plain 04090409.
static BOOL standard(HKL layout, WORD lang) {
    return (DWORD)(UINT_PTR)layout == (DWORD)MAKELONG(lang, lang);
}

BOOL rya_standard_layout(HKL layout) {
    return standard(layout, US) || standard(layout, RU);
}

static BOOL focus(Position *pos) {
    GUITHREADINFO info = {0};
    info.cbSize = sizeof(info);
    HWND root = GetForegroundWindow();
    DWORD pid = 0;
    DWORD tid = root ? GetWindowThreadProcessId(root, &pid) : 0;
    if (!running || !tid || pid == GetCurrentProcessId() ||
        !GetGUIThreadInfo(tid, &info) || info.hwndActive != root || !info.hwndFocus ||
        info.hwndCapture || info.flags & (GUI_INMENUMODE | GUI_INMOVESIZE | GUI_POPUPMENUMODE))
        return FALSE;
    HWND field = info.hwndFocus;
    if (GetWindowThreadProcessId(field, NULL) != tid || GetAncestor(field, GA_ROOT) != root ||
        !IsWindowVisible(field) || !IsWindowEnabled(field) || !IsWindowUnicode(field))
        return FALSE;
    WCHAR cls[64];
    if (!RealGetWindowClassW(field, cls, 64)) return FALSE;
    BOOL plain = !_wcsicmp(cls, L"Edit");
    if (!plain && _wcsicmp(cls, L"RichEdit20W") && _wcsicmp(cls, L"RICHEDIT50W"))
        return FALSE;
    LONG_PTR style = GetWindowLongPtrW(field, GWL_STYLE);
    if (!style || style & (ES_PASSWORD | ES_READONLY | ES_UPPERCASE | ES_LOWERCASE) ||
        (plain && (style & ES_NUMBER))) return FALSE;
    // On Windows 10 a fixed-height multiline Edit without vertical scrolling
    // undoes EM_REPLACESEL by deleting the replacement, losing the original.
    if (plain && (style & ES_MULTILINE) && !(style & (ES_AUTOVSCROLL | WS_VSCROLL))) return FALSE;
    HKL layout = GetKeyboardLayout(tid);
    if (!rya_standard_layout(layout)) return FALSE;
    LRESULT mask;
    if (!message(field, EM_GETPASSWORDCHAR, 0, 0, &mask) || mask) return FALSE;
    *pos = (Position){root, field, pid, tid, 0, 0, layout};
    return TRUE;
}

// All pointers are for standard, system-marshalled messages below WM_USER.
static BOOL position(Position *pos, DWORD *begin) {
    if (!focus(pos)) return FALSE;
    DWORD first = MAXDWORD, last = MAXDWORD;
    LRESULT size;
    if (!message(pos->field, EM_GETSEL, (WPARAM)&first, (LPARAM)&last, NULL) ||
        first > last || last == MAXDWORD ||
        !message(pos->field, WM_GETTEXTLENGTH, 0, 0, &size) || size < 0 ||
        size > INT_MAX || last > (DWORD)size) return FALSE;
    if (!begin && first != last) return FALSE;
    if (begin) *begin = first;
    pos->caret = last;
    pos->length = (DWORD)size;
    return TRUE;
}

static BOOL still_here(const Position *p, DWORD start, unsigned epoch) {
    Position live;
    DWORD first;
    return epoch == generation && position(&live, &first) && same_field(p, &live) &&
           live.length == p->length && first == start && p->caret == live.caret &&
           GetForegroundWindow() == p->root;
}

// Request only the current visual line up to the caret. Never convert the
// suffix of a clipped word or read the entire document to find a boundary.
static size_t prefix(const Position *p, WCHAR *out) {
    LRESULT row, start, n;
    if (!message(p->field, EM_LINEFROMCHAR, p->caret, 0, &row) || row < 0 ||
        !message(p->field, EM_LINEINDEX, (WPARAM)row, 0, &start) ||
        start < 0 || start >= p->caret || p->caret - start > LIMIT) return 0;
    size_t count = p->caret - start;
    out[0] = (WCHAR)count;
    if (!message(p->field, EM_GETLINE, (WPARAM)row, (LPARAM)out, &n) ||
        n != (LRESULT)count || out[count - 1] != L' ') return 0;
    out[count] = 0;
    return count;
}

// A visual wrap can split a single identifier. A hard newline has at least
// one code unit between the end of one line and the start of the next.
static BOOL line_boundary(const Position *p, DWORD start) {
    if (!start) return TRUE;
    LRESULT row, prev, width;
    return message(p->field, EM_LINEFROMCHAR, start, 0, &row) && row > 0 &&
           message(p->field, EM_LINEINDEX, (WPARAM)row - 1, 0, &prev) &&
           prev >= 0 && prev < start &&
           message(p->field, EM_LINELENGTH, (WPARAM)prev, 0, &width) &&
           width >= 0 && width < start - prev;
}

// Selection is temporary. If the editor moves focus synchronously during
// EM_SETSEL, collapse just our selection without reading an inactive field.
static void unselect(const Position *p, DWORD start) {
    DWORD pid = 0, first = MAXDWORD, last = MAXDWORD;
    LRESULT length;
    if (GetWindowThreadProcessId(p->field, &pid) == p->tid && pid == p->pid &&
        GetAncestor(p->field, GA_ROOT) == p->root &&
        message(p->field, WM_GETTEXTLENGTH, 0, 0, &length) && length == p->length &&
        message(p->field, EM_GETSEL, (WPARAM)&first, (LPARAM)&last, NULL) &&
        first == start && last == p->caret)
        message(p->field, EM_SETSEL, p->caret, p->caret, NULL);
}

HKL rya_opposite(HKL layout) {
    HKL layouts[64];
    int n = GetKeyboardLayoutList(64, layouts);
    WORD wanted = LOWORD((UINT_PTR)layout) == RU ? US : RU;
    for (int i = 0; i < n; ++i)
        if (standard(layouts[i], wanted))
            return layouts[i];
    return NULL;
}

static void correct(const Position *p, unsigned epoch) {
    WCHAR before[LIMIT + 1], changed[LIMIT + 1], current[LIMIT + 1];
    size_t n = prefix(p, before);
    if (n < 4) goto done;
    HKL target = rya_opposite(p->layout);
    if (!target || !still_here(p, p->caret, epoch)) goto done;
    memcpy(changed, before, (n + 1) * sizeof(WCHAR));
    size_t suffix = rya_auto_utf16(changed, n, LOWORD((UINT_PTR)p->layout) == RU, spell_known);
    if (!suffix || suffix > n || !still_here(p, p->caret, epoch) ||
        prefix(p, current) != n || wmemcmp(before, current, n) ||
        !still_here(p, p->caret, epoch)) goto done;

    DWORD start = p->caret - (DWORD)suffix;
    if (suffix == n && !line_boundary(p, start)) goto done;
    // Include the separator so EM_REPLACESEL leaves the caret after the space.
    if (!still_here(p, p->caret, epoch)) goto done;
    if (!message(p->field, EM_SETSEL, start, p->caret, NULL) ||
        !still_here(p, start, epoch) || prefix(p, current) != n ||
        wmemcmp(before, current, n) || !still_here(p, start, epoch) ||
        !message(p->field, EM_REPLACESEL, TRUE, (LPARAM)(changed + n - suffix), NULL)) {
        unselect(p, start);
        goto done;
    }
    if (still_here(p, p->caret, epoch) && prefix(p, current) == n &&
        !wmemcmp(changed, current, n) && still_here(p, p->caret, epoch))
        message(p->field, WM_INPUTLANGCHANGEREQUEST, 0, (LPARAM)target, NULL);
done:
    SecureZeroMemory(before, sizeof(before));
    SecureZeroMemory(current, sizeof(current));
    SecureZeroMemory(changed, sizeof(changed));
}

BOOL rya_start(void) {
    if (running) return TRUE;
    if (busy) return FALSE;
    ++generation;
    previous = (Position){0};
    com_ready = SUCCEEDED(CoInitializeEx(NULL, COINIT_APARTMENTTHREADED));
    if (com_ready) spell_start();
    running = TRUE;
    return TRUE;
}

static void release(void) {
    spell_stop();
    if (com_ready) CoUninitialize();
    com_ready = FALSE;
}

void rya_stop(void) {
    if (!running) return;
    ++generation;
    running = FALSE;
    previous = (Position){0};
    if (!busy) release();
}

void rya_tick(void) {
    if (!running || busy) return;
    busy = TRUE;
    Position now;
    if (position(&now, NULL)) {
        Position prior = previous;
        previous = now;
        // Entering an existing field, moving the caret, deleting, undoing or
        // pasting a block is not a request to change an old word.
        DWORD delta = now.caret - prior.caret;
        if (same_field(&prior, &now) && delta == 1 &&
            now.length - prior.length == delta && now.caret >= 4)
            correct(&now, generation);
    } else {
        previous = (Position){0};
    }
    busy = FALSE;
    if (!running) release();
}
