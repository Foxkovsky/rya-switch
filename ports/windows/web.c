// Optional adapter for editable Chromium surfaces. UI Automation belongs on
// its own MTA thread. Never subscribe to keyboard events or fetch Value.Value.
#define _WIN32_WINNT 0x0A00
#define WIN32_LEAN_AND_MEAN
#define COBJMACROS
#include <windows.h>
#include <wchar.h>
#include <objbase.h>
#include <oleauto.h>
#include <initguid.h>
#include <uiautomationclient.h>
#include "auto.h"
#include "rya.h"
#include "spell.h"
#include "web.h"

enum { LIMIT = 256, RUSSIAN = 0x0419 };

typedef struct {
    HWND root, field;
    DWORD pid, tid;
    HKL layout;
    IUIAutomationElement *element;
    IUIAutomationTextPattern *text;
    IUIAutomationTextRange *caret;
    int offset;
} Field;

static LONG volatile generation;
static PVOID volatile owner;

static void report_error(LONG id, BOOL interrupted) {
    if (InterlockedCompareExchange(&generation, 0, 0) == id)
        PostMessageW((HWND)InterlockedCompareExchangePointer(&owner, NULL, NULL),
                     WM_RYA_WEB_ERROR, (WPARAM)id, interrupted);
}

BOOL web_error_is_current(WPARAM id) {
    return InterlockedCompareExchange(&generation, 0, 0) == (LONG)id;
}

static BOOL active(LONG id) {
    return InterlockedCompareExchange(&generation, 0, 0) == id;
}

static void clear(Field *f) {
    if (f->caret) IUIAutomationTextRange_Release(f->caret);
    if (f->text) IUIAutomationTextPattern_Release(f->text);
    if (f->element) IUIAutomationElement_Release(f->element);
    *f = (Field){0};
}

static BOOL foreground(Field *f) {
    HWND root = GetForegroundWindow();
    DWORD pid = 0, tid = root ? GetWindowThreadProcessId(root, &pid) : 0;
    GUITHREADINFO info = {0};
    info.cbSize = sizeof(info);
    if (!tid || pid == GetCurrentProcessId() || !GetGUIThreadInfo(tid, &info) ||
        info.hwndActive != root || !info.hwndFocus || info.hwndCapture ||
        info.flags & (GUI_INMENUMODE | GUI_INMOVESIZE | GUI_POPUPMENUMODE)) return FALSE;
    HWND field = info.hwndFocus;
    WCHAR cls[64];
    if (GetWindowThreadProcessId(field, NULL) != tid || GetAncestor(field, GA_ROOT) != root ||
        !IsWindowVisible(field) || !IsWindowEnabled(field) || !IsWindowUnicode(field) ||
        !RealGetWindowClassW(field, cls, 64) || wcscmp(cls, L"Chrome_WidgetWin_1")) return FALSE;
    HKL layout = GetKeyboardLayout(tid);
    if (!rya_standard_layout(layout)) return FALSE;
    f->root = root;
    f->field = field;
    f->pid = pid;
    f->tid = tid;
    f->layout = layout;
    return TRUE;
}

static BOOL same_host(const Field *a, const Field *b) {
    return a->root == b->root && a->field == b->field && a->pid == b->pid &&
           a->tid == b->tid && a->layout == b->layout;
}

static BOOL same_element(IUIAutomation *client, const Field *f, IUIAutomationElement *e) {
    BOOL same = FALSE;
    return f->element && e &&
        SUCCEEDED(IUIAutomation_CompareElements(client, f->element, e, &same)) && same;
}

static BOOL editable(IUIAutomationElement *e) {
    CONTROLTYPEID type = 0;
    BOOL focused = FALSE, enabled = FALSE, readonly = TRUE;
    VARIANT pwd;
    VariantInit(&pwd);
    // Ignore UIA's default false if the provider cannot identify password fields.
    BOOL plain = SUCCEEDED(IUIAutomationElement_GetCurrentPropertyValueEx(
        e, UIA_IsPasswordPropertyId, TRUE, &pwd)) &&
        V_VT(&pwd) == VT_BOOL && V_BOOL(&pwd) == VARIANT_FALSE;
    VariantClear(&pwd);
    if (!plain || FAILED(IUIAutomationElement_get_CurrentControlType(e, &type)) ||
        type != UIA_EditControlTypeId ||
        FAILED(IUIAutomationElement_get_CurrentHasKeyboardFocus(e, &focused)) || !focused ||
        FAILED(IUIAutomationElement_get_CurrentIsEnabled(e, &enabled)) || !enabled) return FALSE;
    IUIAutomationValuePattern *value = NULL;
    if (FAILED(IUIAutomationElement_GetCurrentPatternAs(e, UIA_ValuePatternId,
          &IID_IUIAutomationValuePattern, (void **)&value)) || !value) return FALSE;
    HRESULT hr = IUIAutomationValuePattern_get_CurrentIsReadOnly(value, &readonly);
    IUIAutomationValuePattern_Release(value);
    return SUCCEEDED(hr) && !readonly;
}

static IUIAutomationTextRange *selection(const Field *f) {
    IUIAutomationTextRangeArray *ranges = NULL;
    IUIAutomationTextRange *range = NULL;
    int n = 0;
    if (SUCCEEDED(IUIAutomationTextPattern_GetSelection(f->text, &ranges)) && ranges) {
        if (SUCCEEDED(IUIAutomationTextRangeArray_get_Length(ranges, &n)) && n == 1)
            IUIAutomationTextRangeArray_GetElement(ranges, 0, &range);
        IUIAutomationTextRangeArray_Release(ranges);
    }
    return range;
}

static BOOL extend(IUIAutomationTextRange *range, int width, int *moved) {
    return SUCCEEDED(IUIAutomationTextRange_MoveEndpointByUnit(
        range, TextPatternRangeEndpoint_Start, TextUnit_Character, -width, moved));
}

static BOOL position(IUIAutomation *client, Field *f) {
    if (FAILED(IUIAutomation_GetFocusedElement(client, &f->element)) || !f->element ||
        !editable(f->element) || FAILED(IUIAutomationElement_GetCurrentPatternAs(
            f->element, UIA_TextPatternId, &IID_IUIAutomationTextPattern, (void **)&f->text)) ||
        !f->text) return FALSE;
    f->caret = selection(f);
    int d = 0;
    IUIAutomationTextRange *doc = NULL;
    if (!f->caret || FAILED(IUIAutomationTextRange_CompareEndpoints(f->caret,
            TextPatternRangeEndpoint_Start, f->caret, TextPatternRangeEndpoint_End, &d)) || d ||
        FAILED(IUIAutomationTextPattern_get_DocumentRange(f->text, &doc)) || !doc) return FALSE;
    // Chromium can put an end caret at the start of the next accessibility
    // node. Never use a long backwards move to obtain text: it can span fields.
    BSTR data = NULL;
    BOOL ok = SUCCEEDED(IUIAutomationTextRange_CompareEndpoints(doc,
        TextPatternRangeEndpoint_End, f->caret, TextPatternRangeEndpoint_End, &d)) && d <= 0 &&
        SUCCEEDED(IUIAutomationTextRange_GetText(doc, LIMIT + 1, &data)) &&
        SysStringLen(data) <= LIMIT;
    if (ok) f->offset = (int)SysStringLen(data);
    if (data) {
        SecureZeroMemory(data, SysStringByteLen(data));
        SysFreeString(data);
    }
    IUIAutomationTextRange_Release(doc);
    return ok;
}

// Bind every read to this editor's own document range, including the final
// verification. Never extend a range into adjacent controls on the page.
static BOOL read_range(const Field *f, IUIAutomationTextRange *range, WCHAR *out, int count) {
    IUIAutomationTextRange *doc = NULL;
    if (FAILED(IUIAutomationTextPattern_get_DocumentRange(f->text, &doc)) || !doc) return FALSE;
    BSTR data = NULL;
    int start = 0;
    // Keep the original caret affinity for Select. Reading from a *copy*
    // whose end is clamped to the document avoids crossing a UIA boundary.
    IUIAutomationTextRange *copy = NULL;
    BOOL ok = SUCCEEDED(IUIAutomationTextRange_CompareEndpoints(doc,
        TextPatternRangeEndpoint_Start, range, TextPatternRangeEndpoint_Start, &start)) &&
        start <= 0 && SUCCEEDED(IUIAutomationTextRange_Clone(range, &copy)) && copy &&
        SUCCEEDED(IUIAutomationTextRange_MoveEndpointByRange(copy,
            TextPatternRangeEndpoint_End, doc, TextPatternRangeEndpoint_End)) &&
        SUCCEEDED(IUIAutomationTextRange_GetText(copy, count + 1, &data)) &&
        data && SysStringLen(data) == (UINT)count && wcslen(data) == (size_t)count;
    if (copy) IUIAutomationTextRange_Release(copy);
    if (ok) memcpy(out, data, count * sizeof(*out));
    if (data) {
        SecureZeroMemory(data, SysStringByteLen(data));
        SysFreeString(data);
    }
    IUIAutomationTextRange_Release(doc);
    return ok;
}

static BOOL live(IUIAutomation *client, const Field *f, LONG id) {
    Field host = {0};
    IUIAutomationElement *now = NULL;
    BOOL ok = active(id) && foreground(&host) && same_host(f, &host) &&
        SUCCEEDED(IUIAutomation_GetFocusedElement(client, &now)) &&
        same_element(client, f, now) && editable(now);
    if (now) IUIAutomationElement_Release(now);
    return ok;
}

static BOOL selected(const Field *f, IUIAutomationTextRange *expected) {
    IUIAutomationTextRange *actual = selection(f);
    if (!actual) return FALSE;
    BOOL same = FALSE;
    HRESULT hr = IUIAutomationTextRange_Compare(expected, actual, &same);
    // Chromium may normalise the final caret to a neighbouring node
    // when it applies Select. Accept only the same start and exact text.
    if (SUCCEEDED(hr) && !same && expected != f->caret) {
        int d = 0;
        BSTR a = NULL, b = NULL;
        same = SUCCEEDED(IUIAutomationTextRange_CompareEndpoints(actual,
            TextPatternRangeEndpoint_Start, expected, TextPatternRangeEndpoint_Start, &d)) &&
            !d && SUCCEEDED(IUIAutomationTextRange_GetText(expected, 56, &a)) &&
            SUCCEEDED(IUIAutomationTextRange_GetText(actual, 56, &b)) && a && b &&
            SysStringLen(a) && SysStringLen(a) < 56 && SysStringLen(a) == SysStringLen(b) &&
            !wmemcmp(a, b, SysStringLen(a));
        if (a) { SecureZeroMemory(a, SysStringByteLen(a)); SysFreeString(a); }
        if (b) { SecureZeroMemory(b, SysStringByteLen(b)); SysFreeString(b); }
    }
    IUIAutomationTextRange_Release(actual);
    return SUCCEEDED(hr) && same;
}

static BOOL idle_since(DWORD time) {
    LASTINPUTINFO li = {sizeof(li), 0};
    return GetLastInputInfo(&li) && time == li.dwTime;
}

// Collapse only a selection we can positively identify as our own.
static void cancel_selection(IUIAutomation *client, const Field *f, IUIAutomationTextRange *word) {
    IUIAutomationElement *current = NULL;
    if (SUCCEEDED(IUIAutomation_GetFocusedElement(client, &current)) && current) {
        if (same_element(client, f, current) && editable(current) && selected(f, word))
            IUIAutomationTextRange_Select(f->caret);
        IUIAutomationElement_Release(current);
    }
}

static void correct(IUIAutomation *client, const Field *f, LONG id, DWORD time) {
    IUIAutomationTextRange *word = NULL;
    WCHAR original[LIMIT] = {0}, changed[LIMIT] = {0}, current[LIMIT] = {0};
    int moved = 0, n = f->offset;
    HKL target = rya_opposite(f->layout);
    if (n < 4 || !target || !live(client, f, id) ||
        FAILED(IUIAutomationTextRange_Clone(f->caret, &word)) || !word ||
        !extend(word, 1, &moved) || moved != -1 || !read_range(f, word, original, 1) ||
        original[0] != L' ' || !extend(word, n - 1, &moved) || moved != 1 - n ||
        !read_range(f, word, original, n)) goto done;
    // Keep preceding lines out of the word decision. Non-BMP or combined
    // characters with different UIA and UTF-16 widths cause a safe refusal.
    int first = n;
    while (first && original[first - 1] != L'\n' && original[first - 1] != L'\r') --first;
    memcpy(changed, original, sizeof(changed));
    int width = (int)rya_auto_utf16(changed + first, n - first,
        LOWORD((UINT_PTR)f->layout) == RUSSIAN, spell_known);
    if (width <= 0 || width > n - first || !live(client, f, id) ||
        !selected(f, f->caret)) goto done;
    // Build the replacement backwards from the caret. Forward movement from
    // the start of a textarea can count a line break differently.
    IUIAutomationTextRange_Release(word);
    word = NULL;
    if (FAILED(IUIAutomationTextRange_Clone(f->caret, &word)) || !word ||
        !extend(word, width, &moved) || moved != -width ||
        !read_range(f, word, current, width) || wmemcmp(current, original + n - width, width) ||
        !idle_since(time) || !active(id) || FAILED(IUIAutomationTextRange_Select(word))) goto done;

    // The renderer applies Select asynchronously. Confirm the exact selection
    // and recheck the UIA child as many inputs can share one native HWND.
    for (int i = 0; i < 10 && live(client, f, id) && !selected(f, word); ++i) Sleep(8);
    if (!live(client, f, id) || !selected(f, word) || !read_range(f, word, current, width) ||
        wmemcmp(current, original + n - width, width) || !idle_since(time)) {
        cancel_selection(client, f, word);
        goto done;
    }
    for (int i = n - width; i < n; ++i) {
        Field host = {0};
        DWORD_PTR result;
        if (!live(client, f, id) || !foreground(&host) || !same_host(f, &host) ||
            !active(id) || !SendMessageTimeoutW(f->field, WM_CHAR, changed[i], 1,
                SMTO_BLOCK | SMTO_ABORTIFHUNG | SMTO_ERRORONEXIT, 50, &result)) {
            if (i == n - width) cancel_selection(client, f, word);
            else report_error(id, TRUE);
            goto done;
        }
    }
    for (int i = 0; i < 10 && active(id); ++i) {
        Sleep(10);
        Field after = {0};
        BOOL ok = foreground(&after) && same_host(f, &after) && position(client, &after) &&
            same_element(client, f, after.element) && after.offset == n &&
            extend(after.caret, width, &moved) && moved == -width &&
            read_range(&after, after.caret, current, width) && !wmemcmp(current, changed + n - width, width);
        clear(&after);
        if (ok && live(client, f, id) && active(id)) {
            DWORD_PTR result;
            SendMessageTimeoutW(f->field, WM_INPUTLANGCHANGEREQUEST, 0, (LPARAM)target,
                SMTO_BLOCK | SMTO_ABORTIFHUNG | SMTO_ERRORONEXIT, 50, &result);
            break;
        }
    }
done:
    if (word) IUIAutomationTextRange_Release(word);
    SecureZeroMemory(original, sizeof(original));
    SecureZeroMemory(current, sizeof(current));
    SecureZeroMemory(changed, sizeof(changed));
}

static DWORD WINAPI run(void *argument) {
    LONG id = (LONG)(INT_PTR)argument;
    IUIAutomation *client = NULL;
    if (FAILED(CoInitializeEx(NULL, COINIT_MULTITHREADED))) { report_error(id, FALSE); return 1; }
    HRESULT hr = CoCreateInstance(&CLSID_CUIAutomation, NULL, CLSCTX_INPROC_SERVER,
                                  &IID_IUIAutomation, (void **)&client);
    if (FAILED(hr) || !client) { report_error(id, FALSE); CoUninitialize(); return 2; }
    spell_start();
    Field previous = {0};
    DWORD last = 0;
    int checks = 0;
    while (active(id)) {
        Sleep(16);
        if (!active(id)) break;
        LASTINPUTINFO li = {sizeof(li), 0};
        Field now = {0};
        if (!foreground(&now) || !GetLastInputInfo(&li)) {
            clear(&previous);
            last = 0;
            continue;
        }
        // Sample only around input, including a second pass for renderer lag.
        if (last != li.dwTime) { last = li.dwTime; checks = 5; }
        if (!checks || GetTickCount() - last < 28) continue;
        --checks;
        if (!position(client, &now)) {
            clear(&now);
            clear(&previous);
            continue;
        }
        if (same_host(&previous, &now) && previous.offset + 1 == now.offset &&
            same_element(client, &previous, now.element)) {
            // Let key-up and accessibility events settle before selecting.
            if (GetTickCount() - last < 42 || !idle_since(last)) {
                clear(&now);
                continue;
            }
            correct(client, &now, id, last);
        }
        clear(&previous);
        // Keep only element identity and numeric offset between samples.
        IUIAutomationTextRange_Release(now.caret);
        IUIAutomationTextPattern_Release(now.text);
        now.caret = NULL;
        now.text = NULL;
        previous = now;
    }
    clear(&previous);
    spell_stop();
    IUIAutomation_Release(client);
    CoUninitialize();
    return 0;
}

BOOL web_start(HWND hwnd) {
    InterlockedExchangePointer(&owner, hwnd);
    LONG id = InterlockedIncrement(&generation);
    HANDLE thread = CreateThread(NULL, 0, run, (void *)(INT_PTR)id, 0, NULL);
    if (!thread) return FALSE;
    CloseHandle(thread);
    return TRUE;
}

void web_stop(void) {
    InterlockedIncrement(&generation);
}
