// User-selected TSF keyboard profile. Space and correction have separate
// undo boundaries. Never keep a TSF lock across a return to the message loop.
#define _WIN32_WINNT 0x0A00
#define WIN32_LEAN_AND_MEAN
#define COBJMACROS
#include <windows.h>
#include <commctrl.h>
#include <limits.h>
#include <wchar.h>
#include <msctf.h>
#include <initguid.h>
#include <inputscope.h>
#include "service.h"
#include "web.h"
#include "rya.h"

// Yield between stages so the client can deliver focus, key and caret
// changes. Elapsed time alone is never authorization to replace a range.
enum { DETECT, SPACE, PREPARE, REPLACE, ABORT };
enum { QUIET_MS = 115, DRAFT_MS = 550, CONFIRM_MS = 40, GRACE_MS = 225 };

// Codex groups adjacent changes while typing. Wait for its undo group
// to close before starting the replacement. Inspect only this process's
// executable name, never a document name or the window title.
static UINT quiet_period(void) {
    WCHAR path[MAX_PATH];
    DWORD size = GetModuleFileNameW(NULL, path, ARRAYSIZE(path));
    if (!size || size >= ARRAYSIZE(path)) return DRAFT_MS;
    const WCHAR *name = wcsrchr(path, L'\\');
    name = name ? name + 1 : path;
    return !_wcsicmp(name, L"ChatGPT.exe") || !_wcsicmp(name, L"Codex.exe")
        ? DRAFT_MS : QUIET_MS;
}

typedef struct {
    ITfEditSession iface;
    LONG refs;
    ITfThreadMgr *mgr;
    ITfContext *ctx;
    HWND panel, focus;
    HANDLE token;
    LANGID lang;
    BOOL committed, terminated, separated;
    ITfCompositionSink sink;
    ITfComposition *composition;
    WCHAR original[56], replacement[56];
    LONG width;
    BOOL aborting, closed, dispatched;
    TfClientId client;
    LONG caret;
    RECT anchor;
    ULONGLONG deadline, due;
    UINT quiet_ms;
    UINT_PTR timer;
    unsigned stage;
    HWND timer_window;
    ITfContextView *view;
} Edit;

static _Thread_local Edit *pending;

void rya_cancel_pending(void) {
    if (pending)
        pending->aborting = TRUE;
}

static BOOL active_profile(Edit *edit) {
    ITfInputProcessorProfiles *profiles = NULL;
    if (CoCreateInstance(&CLSID_TF_InputProcessorProfiles, NULL, CLSCTX_INPROC_SERVER,
        &IID_ITfInputProcessorProfiles, (void **)&profiles) != S_OK || !profiles) return FALSE;
    LANGID lang = 0;
    GUID id;
    HRESULT hr = ITfInputProcessorProfiles_GetActiveLanguageProfile(profiles,
        &rya_service_id, &lang, &id);
    ITfInputProcessorProfiles_Release(profiles);
    if (hr != S_OK || lang != edit->lang) return FALSE;
    for (size_t i = 0; i < ARRAYSIZE(rya_languages); ++i)
        if (lang == rya_languages[i].lang && IsEqualGUID(&id, &rya_languages[i].id))
            return TRUE;
    return FALSE;
}

static BOOL caret_at(ITfRange *range, LONG *position) {
    ITfRangeACP *acp = NULL;
    if (ITfRange_QueryInterface(range, &IID_ITfRangeACP, (void **)&acp) != S_OK || !acp)
        return FALSE;
    LONG offset = -1, length = -1;
    HRESULT hr = ITfRangeACP_GetExtent(acp, &offset, &length);
    ITfRangeACP_Release(acp);
    if (hr != S_OK || offset < 0 || offset >= LONG_MAX || length != 0) return FALSE;
    *position = offset;
    return TRUE;
}

// Two editors in a single Chromium view can expose the same TSF context,
// text and ACP offset. A change of caret line or a large horizontal jump
// cancels the edit even if the second editor contains an identical draft.
static BOOL caret_rect(Edit *edit, TfEditCookie ec, ITfRange *range, RECT *rect) {
    BOOL clipped = TRUE;
    return ITfContextView_GetTextExt(edit->view, ec, range, rect, &clipped) == S_OK &&
           !clipped && rect->bottom > rect->top;
}

static BOOL expected_caret(Edit *edit, TfEditCookie ec, ITfRange *range) {
    LONG position = -1;
    RECT rect;
    if (!caret_at(range, &position) || position != edit->caret + (edit->separated ? 1 : 0) ||
        !caret_rect(edit, ec, range, &rect)) return FALSE;
    // The initial space can advance the caret by up to one line height.
    // Once prepared there is no further text input before the final write.
    LONGLONG height = (LONGLONG)edit->anchor.bottom - edit->anchor.top;
    LONGLONG x = (LONGLONG)rect.left - edit->anchor.left;
    LONGLONG y = (LONGLONG)rect.top - edit->anchor.top;
    LONGLONG limit = edit->stage == PREPARE ? height : 2;
    if (y < -2 || y > 2 || x < -limit || x > limit) return FALSE;
    if (edit->stage == PREPARE) edit->anchor = rect;
    return TRUE;
}

static HWND panel(void) {
    HWND h = FindWindowW(RYA_WINDOW_CLASS, NULL);
    DWORD pid;
    if (!h || !GetWindowThreadProcessId(h, &pid) || pid == GetCurrentProcessId()) return NULL;
    return h;
}

BOOL rya_edit_enabled(void) {
    HWND h = panel();
    return h && GetPropW(h, RYA_TSF_ENABLED);
}

static BOOL same_field(Edit *edit) {
    ITfDocumentMgr *doc = NULL;
    ITfContext *context = NULL;
    BOOL active = FALSE;
    BOOL ok = ITfThreadMgr_IsThreadFocus(edit->mgr, &active) == S_OK && active &&
              ITfThreadMgr_GetFocus(edit->mgr, &doc) == S_OK && doc &&
              ITfDocumentMgr_GetTop(doc, &context) == S_OK && context == edit->ctx;
    if (context) ITfContext_Release(context);
    if (doc) ITfDocumentMgr_Release(doc);
    ITfContextView *view = NULL;
    ok = ok && ITfContext_GetActiveView(edit->ctx, &view) == S_OK && view && view == edit->view;
    if (view) ITfContextView_Release(view);
    return ok && !edit->aborting && pending == edit && edit->deadline >= GetTickCount64() &&
        edit->panel == panel() && GetPropW(edit->panel, RYA_TSF_ENABLED) == edit->token &&
           GetFocus() == edit->focus && GetForegroundWindow() == GetAncestor(edit->focus, GA_ROOT);
}

static BOOL disabled(ITfCompartmentMgr *mgr, const GUID *id) {
    ITfCompartment *state = NULL;
    VARIANT value;
    VariantInit(&value);
    if (ITfCompartmentMgr_GetCompartment(mgr, id, &state) != S_OK || !state) return TRUE;
    HRESULT hr = ITfCompartment_GetValue(state, &value);
    BOOL deny = FAILED(hr) || !(value.vt == VT_EMPTY || (value.vt == VT_I4 && !value.lVal));
    VariantClear(&value);
    ITfCompartment_Release(state);
    return deny;
}

static BOOL available(ITfContext *ctx) {
    TF_STATUS status;
    ITfCompartmentMgr *mgr = NULL;
    if (ITfContext_GetStatus(ctx, &status) != S_OK ||
        status.dwDynamicFlags & (TF_SD_READONLY | TF_SD_LOADING) ||
        status.dwStaticFlags & TF_SS_DISJOINTSEL || !(status.dwStaticFlags & TS_SS_NOHIDDENTEXT) ||
        ITfContext_QueryInterface(ctx, &IID_ITfCompartmentMgr, (void **)&mgr) != S_OK)
        return FALSE;
    BOOL ok = !disabled(mgr, &GUID_COMPARTMENT_KEYBOARD_DISABLED) &&
              !disabled(mgr, &GUID_COMPARTMENT_EMPTYCONTEXT);
    ITfCompartmentMgr_Release(mgr);
    return ok;
}

static BOOL writable(ITfContext *ctx) {
    if (!available(ctx)) return FALSE;
    BOOL ok;
    ITfContextComposition *owner = NULL;
    IEnumITfCompositionView *list = NULL;
    ITfCompositionView *composition = NULL;
    ULONG count = 0;
    ok = ITfContext_QueryInterface(ctx, &IID_ITfContextComposition, (void **)&owner) == S_OK &&
         ITfContextComposition_EnumCompositions(owner, &list) == S_OK && list &&
         SUCCEEDED(IEnumITfCompositionView_Next(list, 1, &composition, &count)) && !count && !composition;
    if (composition) ITfCompositionView_Release(composition);
    if (list) IEnumITfCompositionView_Release(list);
    if (owner) ITfContextComposition_Release(owner);
    return ok;
}

// Require positive scope information from the text store. In particular,
// never fall back to reading the value in an editor without this property.
static BOOL ordinary(ITfContext *ctx, TfEditCookie cookie, ITfRange *range) {
    ITfReadOnlyProperty *property = NULL;
    ITfInputScope *scope = NULL;
    InputScope *values = NULL;
    UINT n = 0;
    VARIANT value;
    VariantInit(&value);
    BOOL ok = ITfContext_GetAppProperty(ctx, &GUID_PROP_INPUTSCOPE, &property) == S_OK && property &&
              ITfReadOnlyProperty_GetValue(property, cookie, range, &value) == S_OK &&
              value.vt == VT_UNKNOWN && value.punkVal &&
              IUnknown_QueryInterface(value.punkVal, &IID_ITfInputScope, (void **)&scope) == S_OK &&
              ITfInputScope_GetInputScopes(scope, &values, &n) == S_OK && values && n;
    for (UINT i = 0; ok && i < n; ++i) {
        InputScope s = values[i];
        ok = s == IS_DEFAULT || s == IS_TEXT || s == IS_CHAT ||
             s == IS_SEARCH || s == IS_SEARCH_INCREMENTAL;
    }
    CoTaskMemFree(values);
    if (scope) ITfInputScope_Release(scope);
    VariantClear(&value);
    if (property) ITfReadOnlyProperty_Release(property);
    return ok;
}

static HRESULT WINAPI edit_query(ITfEditSession *self, REFIID iid, void **out) {
    if (!out) return E_POINTER;
    *out = NULL;
    if (IsEqualIID(iid, &IID_ITfCompositionSink))
        *out = &((Edit *)self)->sink;
    else if (IsEqualIID(iid, &IID_IUnknown) || IsEqualIID(iid, &IID_ITfEditSession))
        *out = self;
    else
        return E_NOINTERFACE;
    ITfEditSession_AddRef(self);
    return S_OK;
}

static ULONG WINAPI edit_add(ITfEditSession *self) {
    return InterlockedIncrement(&((Edit *)self)->refs);
}

static ULONG WINAPI edit_drop(ITfEditSession *self) {
    Edit *edit = (Edit *)self;
    LONG n = InterlockedDecrement(&edit->refs);
    if (!n) {
        if (edit->view) ITfContextView_Release(edit->view);
        ITfContext_Release(edit->ctx);
        ITfThreadMgr_Release(edit->mgr);
        SecureZeroMemory(edit, sizeof(*edit));
        HeapFree(GetProcessHeap(), 0, edit);
        rya_module_release();
    }
    return n;
}

static Edit *owner(ITfCompositionSink *sink) {
    return CONTAINING_RECORD(sink, Edit, sink);
}

static HRESULT WINAPI sink_query(ITfCompositionSink *self, REFIID iid, void **out) {
    return edit_query(&owner(self)->iface, iid, out);
}

static ULONG WINAPI sink_add(ITfCompositionSink *self) {
    return edit_add(&owner(self)->iface);
}

static ULONG WINAPI sink_drop(ITfCompositionSink *self) {
    return edit_drop(&owner(self)->iface);
}

static HRESULT WINAPI terminated(ITfCompositionSink *self, TfEditCookie ec, ITfComposition *which) {
    (void)ec;
    if (!owner(self)->composition || which == owner(self)->composition)
        owner(self)->terminated = TRUE;
    return S_OK;
}

static ITfCompositionSinkVtbl callbacks = {sink_query, sink_add, sink_drop, terminated};

static BOOL collapsed(ITfRange *range, TfEditCookie ec) {
    BOOL empty = FALSE;
    return ITfRange_IsEmpty(range, ec, &empty) == S_OK && empty;
}

// In Chromium a correction made in the original typing transaction can
// undo the whole word. Commit the requested separator first, only for a
// recognized candidate. Other spaces go straight to the editor.
static HRESULT WINAPI correct(ITfEditSession *self, TfEditCookie ec) {
    Edit *edit = (Edit *)self;
    TF_SELECTION sel = {0};
    ITfRange *span = NULL;
    ULONG found = 0;
    WCHAR text[256];
    LONG moved = 0;
    ULONG count = 0;
    if (!same_field(edit) || !writable(edit->ctx) ||
        ITfContext_GetSelection(edit->ctx, ec, TF_DEFAULT_SELECTION, 1, &sel, &found) != S_OK ||
        found != 1 || !sel.range || sel.style.fInterimChar || !collapsed(sel.range, ec) ||
        !ordinary(edit->ctx, ec, sel.range) ||
        ITfRange_Clone(sel.range, &span) != S_OK ||
        FAILED(ITfRange_ShiftStart(span, ec, -255, &moved, NULL)) || moved >= 0 ||
        !ordinary(edit->ctx, ec, span) || !same_field(edit) ||
        ITfRange_GetText(span, ec, 0, text, 255, &count) != S_OK || count > 255 || (LONG)count != -moved)
        goto done;
    // Ignore earlier paragraphs. Never treat a clipped identifier as a word.
    LONG read = (LONG)count, begin = read;
    while (begin && text[begin-1] != L'\r' && text[begin-1] != L'\n') --begin;
    text[read] = L' ';
    LONG width = (LONG)rya_auto_utf16(text + begin, read + 1 - begin, edit->lang == 0x0419, NULL);
    if (width <= 1 || width > read + 1 - begin || (read == 255 && width == 256)) goto done;
    LONG offset = read + 1 - width;
    if (FAILED(ITfRange_ShiftStart(span, ec, offset, &moved, NULL)) || moved != offset ||
        !ordinary(edit->ctx, ec, span) || !same_field(edit)) goto done;
    if (width > (LONG)ARRAYSIZE(edit->replacement)) goto done;
    ITfContextComposition *composer = NULL;
    if (ITfContext_QueryInterface(edit->ctx, &IID_ITfContextComposition,
                                  (void **)&composer) != S_OK) goto done;
    ULONG n = 0;
    if (caret_at(sel.range, &edit->caret) && caret_rect(edit, ec, sel.range, &edit->anchor) &&
        ITfRange_GetText(span, ec, 0, edit->original, width - 1, &n) == S_OK &&
        (LONG)n == width - 1 && same_field(edit)) {
        edit->width = width;
        edit->original[n] = L' ';
        memcpy(edit->replacement, text + offset, width * sizeof(WCHAR));
        if (ITfContextComposition_StartComposition(composer, ec, sel.range, &edit->sink,
                                                    &edit->composition) != S_OK)
            edit->terminated = TRUE;
    }
    ITfContextComposition_Release(composer);
done:
    SecureZeroMemory(text, sizeof(text));
    if (span) ITfRange_Release(span);
    if (sel.range) ITfRange_Release(sel.range);
    return edit->composition ? S_OK : S_FALSE;
}

static HRESULT WINAPI separate(ITfEditSession *self, TfEditCookie ec) {
    Edit *edit = (Edit *)self;
    ITfRange *span = NULL, *word = NULL;
    TF_SELECTION sel = {0};
    LONG shift = 0;
    ULONG n = 0, found = 0;
    WCHAR check[56];
    BOOL at_end = FALSE;
    if (edit->terminated || !same_field(edit) || !available(edit->ctx) ||
        ITfComposition_GetRange(edit->composition, &span) != S_OK || !span ||
        ITfContext_GetSelection(edit->ctx, ec, TF_DEFAULT_SELECTION, 1, &sel, &found) != S_OK ||
        found != 1 || !sel.range || sel.style.fInterimChar || !collapsed(sel.range, ec) ||
        !expected_caret(edit, ec, sel.range) ||
        ITfRange_IsEqualEnd(span, ec, sel.range, TF_ANCHOR_END, &at_end) != S_OK || !at_end ||
        !collapsed(span, ec) || !ordinary(edit->ctx, ec, span) ||
        ITfRange_Clone(span, &word) != S_OK ||
        FAILED(ITfRange_ShiftStart(word, ec, 1-edit->width, &shift, NULL)) ||
        shift != 1-edit->width || !ordinary(edit->ctx, ec, word) ||
        ITfRange_GetText(word, ec, 0, check, ARRAYSIZE(check), &n) != S_OK ||
        (LONG)n != edit->width - 1 || wmemcmp(check, edit->original, n) ||
        !same_field(edit) || edit->terminated) goto cleanup;
    if (ITfRange_SetText(span, ec, 0, L" ", 1) == S_OK) {
        edit->separated = TRUE;
        if (same_field(edit) && ITfRange_Collapse(span, ec, TF_ANCHOR_END) == S_OK) {
            TF_SELECTION caret = {span, {TF_AE_NONE, FALSE}};
            if (ITfContext_SetSelection(edit->ctx, ec, 1, &caret) != S_OK) edit->aborting = TRUE;
        } else edit->aborting = TRUE;
    }
cleanup:
    SecureZeroMemory(check, sizeof(check));
    if (word) ITfRange_Release(word);
    if (span) ITfRange_Release(span);
    if (sel.range) ITfRange_Release(sel.range);
    return edit->separated ? S_OK : S_FALSE;
}

// A rich editor may normalize the newly inserted final space to NBSP.
// Only allow that change before starting the composition. From then on
// the entire range, including the actual separator, must match exactly.
static BOOL match_separator(Edit *edit, const WCHAR *text, ULONG length) {
    if (edit->width < 2 || length != (ULONG)edit->width ||
        wmemcmp(text, edit->original, length - 1)) return FALSE;
    WCHAR last = text[length - 1];
    if (last != L' ' && last != 0x00a0) return FALSE;
    edit->original[length - 1] = last;
    edit->replacement[length - 1] = last;
    return TRUE;
}

static HRESULT WINAPI commit(ITfEditSession *self, TfEditCookie ec) {
    Edit *edit = (Edit *)self;
    ITfRange *span = NULL;
    TF_SELECTION sel = {0};
    ULONG n = 0, found = 0;
    WCHAR check[56];
    BOOL at_end = FALSE;
    // Put an existing word into composition before changing it. Creating
    // and replacing in the same lock can cause a second insertion after
    // the page moves focus in response to its first input event.
    if (edit->stage == PREPARE && !edit->composition) {
        LONG moved = 0;
        ITfContextComposition *composer = NULL;
        if (same_field(edit) && writable(edit->ctx) &&
            ITfContext_GetSelection(edit->ctx, ec, TF_DEFAULT_SELECTION, 1, &sel, &found) == S_OK &&
            found == 1 && sel.range && !sel.style.fInterimChar && collapsed(sel.range, ec) &&
            expected_caret(edit, ec, sel.range) && ordinary(edit->ctx, ec, sel.range) &&
            ITfRange_Clone(sel.range, &span) == S_OK &&
            SUCCEEDED(ITfRange_ShiftStart(span, ec, -edit->width, &moved, NULL)) &&
            moved == -edit->width && ordinary(edit->ctx, ec, span) &&
            ITfRange_GetText(span, ec, 0, check, ARRAYSIZE(check), &n) == S_OK &&
            match_separator(edit, check, n) &&
            ITfContext_QueryInterface(edit->ctx, &IID_ITfContextComposition,
                                      (void **)&composer) == S_OK && same_field(edit)) {
            if (ITfContextComposition_StartComposition(composer, ec, span, &edit->sink,
                                                        &edit->composition) != S_OK)
                edit->terminated = TRUE;
        }
        if (composer) ITfContextComposition_Release(composer);
        goto finish;
    }
    if (edit->aborting || edit->terminated || !same_field(edit) || !available(edit->ctx) ||
        ITfComposition_GetRange(edit->composition, &span) != S_OK || !span ||
        ITfContext_GetSelection(edit->ctx, ec, TF_DEFAULT_SELECTION, 1, &sel, &found) != S_OK ||
        found != 1 || !sel.range || sel.style.fInterimChar || !collapsed(sel.range, ec) ||
        !expected_caret(edit, ec, sel.range) ||
        ITfRange_IsEqualEnd(span, ec, sel.range, TF_ANCHOR_END, &at_end) != S_OK || !at_end ||
        !ordinary(edit->ctx, ec, span) ||
        ITfRange_GetText(span, ec, 0, check, ARRAYSIZE(check), &n) != S_OK ||
        (LONG)n != edit->width || wmemcmp(check, edit->original, n) ||
        !same_field(edit) || edit->terminated) goto cleanup;
    if (ITfRange_SetText(span, ec, TF_ST_CORRECTION, edit->replacement, edit->width) == S_OK) {
        // The text has already changed. Never retry a rejected caret move
        // or switch profiles when the editor refused the final selection.
        if (same_field(edit) && ITfRange_Collapse(span, ec, TF_ANCHOR_END) == S_OK &&
            same_field(edit)) {
            TF_SELECTION caret = {span, {TF_AE_NONE, FALSE}};
            edit->committed = ITfContext_SetSelection(edit->ctx, ec, 1, &caret) == S_OK;
        }
        if (!edit->committed) edit->aborting = TRUE;
    }
cleanup:
finish:
    SecureZeroMemory(check, sizeof(check));
    if (sel.range) ITfRange_Release(sel.range);
    if (span) ITfRange_Release(span);
    return edit->committed ? S_OK : S_FALSE;
}

static HRESULT WINAPI apply(ITfEditSession *self, TfEditCookie ec) {
    Edit *edit = (Edit *)self;
    HRESULT hr = S_FALSE;
    if (!edit->aborting && !edit->terminated && same_field(edit) && active_profile(edit) &&
            same_field(edit)) {
        if (edit->stage == DETECT) return correct(self, ec);
        if (edit->stage == SPACE && edit->composition)
            hr = separate(self, ec);
        if (edit->stage == PREPARE && !edit->composition) {
            commit(self, ec);
            return edit->composition && !edit->terminated ? S_OK : S_FALSE;
        }
        if (edit->stage == REPLACE && edit->composition)
            hr = commit(self, ec);
    }
    if (edit->composition && !edit->terminated && !edit->closed) {
        if (ITfComposition_EndComposition(edit->composition, ec) == S_OK)
            edit->closed = TRUE;
        else edit->aborting = TRUE;
    }
    return hr;
}

static ITfEditSessionVtbl methods = {edit_query, edit_add, edit_drop, apply};

static BOOL request(Edit *edit, unsigned stage) {
    edit->stage = stage;
    HRESULT result = E_FAIL;
    HRESULT hr = ITfContext_RequestEditSession(edit->ctx, edit->client,
        &edit->iface, TF_ES_READWRITE | TF_ES_SYNC, &result);
    if (hr != S_OK || result != S_OK) edit->aborting = TRUE;
    return !edit->aborting && !edit->terminated && same_field(edit);
}

static void close_composition(Edit *edit) {
    if (!edit->composition) return;
    if (!edit->closed && !edit->terminated) {
        edit->aborting = TRUE;
        request(edit, ABORT); /* Cleanup only, never a delayed write. */
    }
    ITfComposition *composition = edit->composition;
    edit->composition = NULL;
    ITfComposition_Release(composition);
}

static void finish(Edit *edit) {
    close_composition(edit);
    SecureZeroMemory(edit->original, sizeof(edit->original));
    SecureZeroMemory(edit->replacement, sizeof(edit->replacement));
    BOOL switched = edit->committed && same_field(edit) && active_profile(edit) && same_field(edit);
    if (pending == edit) pending = NULL;
    if (switched)
        rya_switch_enabled_profile(edit->lang == 0x0409 ? 0x0419 : 0x0409);
}

// End any outstanding composition *before* letting a following keystroke
// through. Waiting for the timer can move that character into the old word.
void rya_before_key(void) {
    Edit *edit = pending;
    if (!edit || edit->aborting) return;
    edit->aborting = TRUE;
    if (!edit->timer_window || edit->dispatched) return;
    edit_add(&edit->iface);
    edit->dispatched = TRUE;
    finish(edit);
    if (edit->timer_window) DestroyWindow(edit->timer_window);
    edit->dispatched = FALSE;
    edit_drop(&edit->iface);
}

static BOOL schedule(Edit *edit, UINT_PTR id) {
    UINT delay = id == 1 ? edit->quiet_ms : CONFIRM_MS;
    edit->due = GetTickCount64() + delay;
    edit->timer = SetTimer(edit->timer_window, id, delay, NULL);
    return edit->timer != 0;
}

static LRESULT CALLBACK timer_proc(HWND hwnd, UINT msg, WPARAM wp, LPARAM lp,
                                   UINT_PTR subclass, DWORD_PTR data) {
    Edit *edit = (Edit *)data;
    if (msg == WM_NCDESTROY) {
        if (edit->timer) KillTimer(hwnd, edit->timer);
        edit->timer = 0;
        edit->timer_window = NULL;
        RemoveWindowSubclass(hwnd, timer_proc, subclass);
        edit->aborting = TRUE;
        if (!edit->dispatched && pending == edit) finish(edit);
        LRESULT result = DefSubclassProc(hwnd, msg, wp, lp);
        edit_drop(&edit->iface); /* window reference */
        return result;
    }
    if (msg != WM_TIMER || wp != edit->timer || edit->dispatched || !edit->timer)
        return DefSubclassProc(hwnd, msg, wp, lp);
    ULONGLONG now = GetTickCount64();
    // A coarse timer may fire a few milliseconds early. A second full
    // interval could exceed the deadline, so wait only for the remainder.
    if (now < edit->due) {
        if (SetTimer(hwnd, wp, (UINT)(edit->due - now), NULL)) return 0;
        edit->aborting = TRUE;
    }
    edit_add(&edit->iface);
    edit->dispatched = TRUE;
    KillTimer(hwnd, edit->timer);
    edit->timer = 0;
    BOOL more = FALSE;
    if (!HIWORD(GetQueueStatus(QS_KEY | QS_MOUSEBUTTON)) &&
        same_field(edit) && active_profile(edit) && same_field(edit)) {
        if (wp == 1) {
            if (request(edit, PREPARE) && edit->composition && edit->timer_window &&
                same_field(edit)) more = schedule(edit, 2);
        } else if (wp == 2 && edit->composition && !edit->terminated) {
            request(edit, REPLACE);
        }
    }
    if (!more) {
        finish(edit);
        if (edit->timer_window) DestroyWindow(edit->timer_window);
    }
    edit->dispatched = FALSE;
    edit_drop(&edit->iface);
    return 0;
}

static BOOL defer(Edit *edit) {
    HWND h = CreateWindowExW(0, L"STATIC", L"", 0, 0, 0, 0, 0, HWND_MESSAGE,
                            NULL, GetModuleHandleW(NULL), NULL);
    if (!h) return FALSE;
    if (!SetWindowSubclass(h, timer_proc, 1, (DWORD_PTR)edit)) {
        DestroyWindow(h);
        return FALSE;
    }
    edit_add(&edit->iface);
    edit->timer_window = h;
    if (schedule(edit, 1)) return TRUE;
    DestroyWindow(h);
    return FALSE;
}

BOOL rya_space(ITfThreadMgr *mgr, TfClientId client, ITfContext *context, LANGID lang) {
    if (pending) {
        rya_cancel_pending();
        return FALSE;
    }
    HWND h = panel(), focus = GetFocus();
    HANDLE token = h ? GetPropW(h, RYA_TSF_ENABLED) : NULL;
    if (!token || !focus || !context || !mgr || (lang != 0x0409 && lang != 0x0419)) return FALSE;
    WCHAR cls[64];
    if (!RealGetWindowClassW(focus, cls, ARRAYSIZE(cls)) || !_wcsicmp(cls, L"Edit") ||
        !_wcsicmp(cls, L"ConsoleWindowClass") || !_wcsicmp(cls, L"CASCADIA_HOSTING_WINDOW_CLASS") ||
        !_wcsicmp(cls, L"RichEdit20W") || !_wcsicmp(cls, L"RICHEDIT50W")) return FALSE;
    Edit *edit = HeapAlloc(GetProcessHeap(), HEAP_ZERO_MEMORY, sizeof(*edit));
    if (!edit) return FALSE;
    rya_module_addref();
    edit->iface.lpVtbl = &methods;
    edit->sink.lpVtbl = &callbacks;
    edit->refs = 1;
    edit->ctx = context;
    edit->mgr = mgr;
    edit->focus = focus;
    edit->panel = h;
    edit->token = token;
    edit->lang = lang;
    edit->client = client;
    edit->quiet_ms = quiet_period();
    edit->deadline = GetTickCount64() + edit->quiet_ms + GRACE_MS;
    pending = edit;
    ITfThreadMgr_AddRef(mgr);
    ITfContext_AddRef(context);
    if (ITfContext_GetActiveView(context, &edit->view) == S_OK && edit->view &&
        request(edit, DETECT) && edit->composition && !edit->terminated)
        request(edit, SPACE);
    close_composition(edit);
    BOOL done = edit->separated;
    BOOL defer_write = done && edit->closed && !edit->terminated && same_field(edit);
    edit->closed = FALSE;
    if (!defer_write || !defer(edit))
        finish(edit);
    edit_drop(&edit->iface);
    return done;
}
