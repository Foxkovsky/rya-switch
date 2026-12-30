#define _WIN32_WINNT 0x0A00
#define WIN32_LEAN_AND_MEAN
#include <windows.h>
#include <stdint.h>
#include <stdlib.h>
#include <wchar.h>
#include "rya.h"
#include "auto.h"
#include "web.h"
#include "service.h"

_Static_assert(sizeof(wchar_t) == 2, "Windows UTF-16 wchar_t required");
#define MAX_UNITS (16u * 1024u * 1024u)
#define S(v) MulDiv((v), (int)g_dpi, 96)
enum { ID_EN_RU = 1001, ID_RU_EN, ID_COPY, ID_MAC, ID_GB, ID_INPUT, ID_OUTPUT, ID_AUTO, ID_WEB, ID_TSF };
static HINSTANCE g_inst;
#define WEB_LABEL L"Разрешить исправления в браузере через расширение RЯ Switch"
static HWND g_tsf, g_web, g_auto, g_input, g_output, g_source, g_result, g_to_ru, g_to_en, g_copy, g_mac, g_gb, g_status;
static BOOL g_test, g_failed, g_enabled;
enum { AUTO_TIMER = 1 };
static UINT_PTR g_web_epoch;

static void disable_service(HWND hwnd) {
    if (RemovePropW(hwnd, RYA_TSF_ENABLED) && !g_test && FAILED(rya_restore_profile()))
        MessageBoxW(hwnd, L"Windows не восстановила список клавиатур. Проверьте его в параметрах языка.",
                    L"RЯ Switch", MB_ICONWARNING);
}

static void stop_auto(HWND hwnd) {
    g_enabled = FALSE;
    disable_service(hwnd);
    CheckDlgButton(hwnd, ID_TSF, BST_UNCHECKED);
    EnableWindow(g_tsf, FALSE);
    CheckDlgButton(hwnd, ID_WEB, BST_UNCHECKED);
    EnableWindow(g_web, FALSE);
    if (g_status) SetWindowTextW(g_status, L"");
    KillTimer(hwnd, AUTO_TIMER);
    rya_stop();
}

static void toggle_auto(HWND hwnd) {
    if (g_enabled) {
        stop_auto(hwnd);
    } else if (rya_start() && SetTimer(hwnd, AUTO_TIMER, 32, NULL)) {
        g_enabled = TRUE;
        EnableWindow(g_web, TRUE);
        EnableWindow(g_tsf, TRUE);
    } else {
        stop_auto(hwnd);
        CheckDlgButton(hwnd, ID_AUTO, BST_UNCHECKED);
        MessageBoxW(hwnd, L"Не удалось включить автопереключение.", L"RЯ Switch", MB_ICONERROR);
    }
    SetWindowTextW(hwnd, g_enabled ? L"RЯ Switch · Авто включено" : L"RЯ Switch");
}
static HFONT g_font;
static UINT g_dpi = 96;
#define E_ALLOC L"Недостаточно памяти для обработки текста."
#define E_LONG  L"Текст слишком длинный (до 16 777 215 кодовых единиц UTF-16)."
#define E_READ  L"Не удалось прочитать текст полностью."
#define E_WRITE L"Не удалось записать результат: текст мог быть обрезан."
#define E_CLIP  L"Не удалось скопировать текст в буфер обмена."

static void fail(HWND hwnd, const wchar_t *msg) {
    if (g_test) { g_failed = TRUE; return; }
    if (g_status) SetWindowTextW(g_status, L"Ошибка");
    MessageBoxW(hwnd, msg, L"RЯ Switch", MB_OK | MB_ICONERROR);
}
static void convert(HWND hwnd, HWND src, HWND dst, uint32_t flags) {
    int len = GetWindowTextLengthW(src);
    if (len == 0) return;
    if (len < 0 || (size_t)len >= MAX_UNITS) { fail(hwnd, E_LONG); return; }
    wchar_t *buf = (wchar_t *)malloc(((size_t)len + 1) * sizeof(wchar_t));
    if (!buf) { fail(hwnd, E_ALLOC); return; }
    int got = GetWindowTextW(src, buf, len + 1);
    if (got != len) { free(buf); fail(hwnd, E_READ); return; }
    buf[len] = L'\0';
    rya_switch_utf16((uint16_t *)buf, (size_t)len, flags);
    if (!SetWindowTextW(dst, buf) || GetWindowTextLengthW(dst) != len) {
        SetWindowTextW(dst, L"");
        free(buf); fail(hwnd, E_WRITE); return;
    }
    free(buf);
    EnableWindow(g_copy, TRUE);
    SetWindowTextW(g_status, L"Готово");
}
static void copy_edit(HWND hwnd, HWND edit) {
    int len = GetWindowTextLengthW(edit);
    if (len == 0) return;
    if (len < 0 || (size_t)len >= MAX_UNITS) { fail(hwnd, E_LONG); return; }
    HGLOBAL h = GlobalAlloc(GMEM_MOVEABLE, ((size_t)len + 1) * sizeof(wchar_t));
    if (!h) { fail(hwnd, E_ALLOC); return; }
    wchar_t *p = (wchar_t *)GlobalLock(h);
    if (!p) { GlobalFree(h); fail(hwnd, E_ALLOC); return; }
    int got = GetWindowTextW(edit, p, len + 1);
    GlobalUnlock(h);
    if (got != len) { GlobalFree(h); fail(hwnd, E_READ); return; }
    if (!OpenClipboard(hwnd)) { GlobalFree(h); fail(hwnd, E_CLIP); return; }
    if (!EmptyClipboard() || !SetClipboardData(CF_UNICODETEXT, h)) {
        CloseClipboard(); GlobalFree(h); fail(hwnd, E_CLIP); return;
    }
    CloseClipboard();
    SetWindowTextW(g_status, L"Скопировано");
}
static HFONT make_font(UINT dpi) {
    NONCLIENTMETRICSW nm; LOGFONTW lf;
    ZeroMemory(&lf, sizeof(lf));
    nm.cbSize = sizeof(nm);
    if (SystemParametersInfoW(SPI_GETNONCLIENTMETRICS, sizeof(nm), &nm, 0)) lf = nm.lfMessageFont;
    else lstrcpynW(lf.lfFaceName, L"Segoe UI", LF_FACESIZE);
    lf.lfHeight = -MulDiv(10, (int)dpi, 72);
    lf.lfWidth = 0;
    return CreateFontIndirectW(&lf);
}

static void layout(HWND hwnd) {
    RECT rc;
    GetClientRect(hwnd, &rc);
    int m = S(18), gap = S(12), col = (rc.right - 2*m - gap) / 2;
    int right = m + col + gap, top = m + S(24), button = S(34);
    int by = rc.bottom - m - button - S(96), height = by - gap - top;
    int half = (col - gap) / 2;
    MoveWindow(g_auto, m, by + button + gap, rc.right - 2*m, S(24), TRUE);
    MoveWindow(g_tsf, m, by + button + gap + S(28), rc.right - 2*m, S(24), TRUE);
    MoveWindow(g_web, m, by + button + gap + S(56), rc.right - 2*m, S(24), TRUE);
    MoveWindow(g_source, m, m, half, S(22), TRUE);
    MoveWindow(g_result, right, m, half, S(22), TRUE);
    MoveWindow(g_mac, m + half, m, col - half, S(20), TRUE);
    MoveWindow(g_gb, right + half, m, col - half, S(20), TRUE);
    MoveWindow(g_input, m, top, col, height, TRUE);
    MoveWindow(g_output, right, top, col, height, TRUE);
    MoveWindow(g_to_ru, m, by, half, button, TRUE);
    MoveWindow(g_to_en, m + half + gap, by, half, button, TRUE);
    MoveWindow(g_status, right, by + S(6), half, S(24), TRUE);
    MoveWindow(g_copy, right + half + gap, by, half, button, TRUE);
}

static BOOL CALLBACK set_font(HWND child, LPARAM font) {
    SendMessageW(child, WM_SETFONT, (WPARAM)font, TRUE);
    return TRUE;
}

static void apply_dpi(HWND hwnd, UINT dpi) {
    g_dpi = dpi ? dpi : 96;
    HFONT font = make_font(g_dpi);
    if (font) {
        EnumChildWindows(hwnd, set_font, (LPARAM)font);
        if (g_font) DeleteObject(g_font);
        g_font = font;
    }
    layout(hwnd);
}

static void invalidate(void) {
    SetWindowTextW(g_output, L"");
    SetWindowTextW(g_status, L"");
    EnableWindow(g_copy, FALSE);
    BOOL ready = GetWindowTextLengthW(g_input) > 0;
    EnableWindow(g_to_ru, ready);
    EnableWindow(g_to_en, ready);
}

static HWND add(HWND parent, LPCWSTR cls, LPCWSTR label, DWORD style, int id) {
    DWORD ex = (id == ID_INPUT || id == ID_OUTPUT) ? WS_EX_CLIENTEDGE : 0;
    return CreateWindowExW(ex, cls, label, WS_CHILD | WS_VISIBLE | style, 0, 0, 0, 0,
                           parent, (HMENU)(INT_PTR)id, g_inst, NULL);
}

static LRESULT CALLBACK window_proc(HWND hwnd, UINT msg, WPARAM wp, LPARAM lp) {
    switch (msg) {
    case WM_CREATE: {
        DWORD edit = WS_TABSTOP | WS_VSCROLL | ES_MULTILINE | ES_AUTOVSCROLL | ES_WANTRETURN;
        g_source = add(hwnd, L"STATIC", L"Исходный текст", SS_LEFT, 0);
        g_input = add(hwnd, L"EDIT", L"", edit, ID_INPUT);
        g_to_ru = add(hwnd, L"BUTTON", L"EN → RU", WS_TABSTOP, ID_EN_RU);
        g_to_en = add(hwnd, L"BUTTON", L"RU → EN", WS_TABSTOP, ID_RU_EN);
        g_result = add(hwnd, L"STATIC", L"Результат", SS_LEFT, 0);
        g_output = add(hwnd, L"EDIT", L"", edit | ES_READONLY, ID_OUTPUT);
        g_copy = add(hwnd, L"BUTTON", L"Копировать", WS_TABSTOP, ID_COPY);
        g_mac = add(hwnd, L"BUTTON", L"Русская (Mac)", WS_TABSTOP | BS_AUTOCHECKBOX, ID_MAC);
        g_gb = add(hwnd, L"BUTTON", L"Английская (GB)", WS_TABSTOP | BS_AUTOCHECKBOX, ID_GB);
        g_status = add(hwnd, L"STATIC", L"", SS_LEFT | SS_ENDELLIPSIS, 0);
        g_auto = add(hwnd, L"BUTTON",
            L"Автопереключение RU ↔ EN в других приложениях после пробела",
            WS_TABSTOP | BS_AUTOCHECKBOX, ID_AUTO);
        g_tsf = add(hwnd, L"BUTTON", L"Без расширений · с профилем ввода RЯ Switch в Windows (эксперимент)",
            WS_TABSTOP | BS_AUTOCHECKBOX | WS_DISABLED, ID_TSF);
        g_web = add(hwnd, L"BUTTON", WEB_LABEL,
            WS_TABSTOP | BS_AUTOCHECKBOX | WS_DISABLED, ID_WEB);
        if (!g_tsf || !g_web || !g_auto || !g_input || !g_output || !g_source || !g_result || !g_to_ru || !g_to_en ||
            !g_mac || !g_gb || !g_copy || !g_status) return -1;
        SendMessageW(g_input, EM_SETLIMITTEXT, MAX_UNITS - 1, 0);
        SendMessageW(g_output, EM_SETLIMITTEXT, MAX_UNITS - 1, 0);
        apply_dpi(hwnd, GetDpiForWindow(hwnd));
        invalidate();
        return 0;
    }
    case WM_SIZE:
        if (wp != SIZE_MINIMIZED && g_status) layout(hwnd);
        return 0;
    case WM_DPICHANGED: {
        const RECT *r = (const RECT *)lp;
        apply_dpi(hwnd, HIWORD(wp));
        SetWindowPos(hwnd, NULL, r->left, r->top, r->right - r->left, r->bottom - r->top,
                     SWP_NOZORDER | SWP_NOACTIVATE);
        return 0;
    }
    case WM_GETMINMAXINFO: {
        MINMAXINFO *size = (MINMAXINFO *)lp;
        size->ptMinTrackSize.x = S(680);
        size->ptMinTrackSize.y = S(368);
        return 0;
    }
    case WM_RYA_WEB_STATE:
        // A nonzero generation authorizes just this continuous opt-in session.
        return g_enabled && IsWindowEnabled(g_web) &&
               IsDlgButtonChecked(hwnd, ID_AUTO) == BST_CHECKED &&
               IsDlgButtonChecked(hwnd, ID_WEB) == BST_CHECKED ? (LRESULT)g_web_epoch : 0;
    case WM_TIMER:
        if (wp == AUTO_TIMER && g_enabled) rya_tick();
        return 0;
    case WM_COMMAND: {
        int id = LOWORD(wp), event = HIWORD(wp);
        if (id == ID_INPUT && (event == EN_CHANGE || event == EN_MAXTEXT || event == EN_ERRSPACE)) {
            invalidate();
            if (event != EN_CHANGE) fail(hwnd, event == EN_MAXTEXT ? E_LONG : E_ALLOC);
        }
        if (event != BN_CLICKED) return 0;
        if (id == ID_AUTO && (HWND)lp == g_auto) toggle_auto(hwnd);
        if (id == ID_TSF && (HWND)lp == g_tsf && g_enabled) {
            if (IsDlgButtonChecked(hwnd, ID_TSF) == BST_CHECKED) {
                if (!g_test && rya_enable_profiles() != S_OK) {
                    CheckDlgButton(hwnd, ID_TSF, BST_UNCHECKED);
                    fail(hwnd, L"Нет доступа к профилям RЯ Switch. Установите службу из комплекта "
                               L"Windows и проверьте наличие языков RU и EN.");
                } else if (!SetPropW(hwnd, RYA_TSF_ENABLED, (HANDLE)++g_web_epoch)) {
                    if (!g_test) rya_restore_profile();
                    CheckDlgButton(hwnd, ID_TSF, BST_UNCHECKED);
                    fail(hwnd, L"Не удалось разрешить исправления в службе ввода Windows.");
                } else {
                    CheckDlgButton(hwnd, ID_WEB, BST_UNCHECKED);
                    EnableWindow(g_web, FALSE);
                    SetWindowTextW(g_status, L"Win+Пробел → RЯ Switch");
                }
            } else {
                disable_service(hwnd);
                SetWindowTextW(g_status, L"");
                EnableWindow(g_web, TRUE);
            }
        }
        if (id == ID_WEB && (HWND)lp == g_web && g_enabled) {
            ++g_web_epoch;
            EnableWindow(g_tsf, IsDlgButtonChecked(hwnd, ID_WEB) != BST_CHECKED);
        }
        if (id == ID_GB || id == ID_MAC) invalidate();
        if (id == ID_COPY) copy_edit(hwnd, g_output);
        if (id == ID_EN_RU || id == ID_RU_EN) {
            uint32_t flags = id == ID_RU_EN ? RYA_REVERSE : 0;
            if (IsDlgButtonChecked(hwnd, ID_MAC) == BST_CHECKED) flags |= RYA_MAC;
            if (IsDlgButtonChecked(hwnd, ID_GB) == BST_CHECKED) flags |= RYA_GB;
            convert(hwnd, g_input, g_output, flags);
        }
        return 0;
    }
    case WM_DESTROY:
        stop_auto(hwnd);
        if (g_font) DeleteObject(g_font);
        PostQuitMessage(0);
        return 0;
    }
    return DefWindowProcW(hwnd, msg, wp, lp);
}

// Exercise the actual edit controls and button notifications off screen.
static BOOL example(LPCWSTR input, HWND button, LPCWSTR expected) {
    wchar_t result[80], source[80];
    if (!SetWindowTextW(g_input, input)) return FALSE;
    // A multiline edit need not send EN_CHANGE for WM_SETTEXT.
    invalidate();
    SendMessageW(button, BM_CLICK, 0, 0);
    GetWindowTextW(g_input, source, 80);
    GetWindowTextW(g_output, result, 80);
    return !g_failed && IsWindowEnabled(g_copy) &&
           wcscmp(input, source) == 0 && wcscmp(result, expected) == 0;
}

static int self_test(void) {
    HWND window = GetParent(g_auto);
    if (g_enabled || IsDlgButtonChecked(window, ID_AUTO) ||
        SendMessageW(window, WM_RYA_WEB_STATE, 0, 0)) return 5;
    SendMessageW(g_auto, BM_CLICK, 0, 0);
    if (!g_enabled || !IsWindowEnabled(g_web) || SendMessageW(window, WM_RYA_WEB_STATE, 0, 0))
        return 6;
    SendMessageW(g_web, BM_CLICK, 0, 0);
    LRESULT epoch = SendMessageW(window, WM_RYA_WEB_STATE, 0, 0);
    if (!epoch) return 8;
    SendMessageW(g_web, BM_CLICK, 0, 0);
    if (SendMessageW(window, WM_RYA_WEB_STATE, 0, 0)) return 9;
    SendMessageW(g_web, BM_CLICK, 0, 0);
    LRESULT next = SendMessageW(window, WM_RYA_WEB_STATE, 0, 0);
    if (!next || next == epoch) return 10;
    if (IsWindowEnabled(g_tsf) || GetPropW(window, RYA_TSF_ENABLED)) return 11;
    SendMessageW(g_web, BM_CLICK, 0, 0);
    SendMessageW(g_tsf, BM_CLICK, 0, 0);
    if (!GetPropW(window, RYA_TSF_ENABLED) || IsWindowEnabled(g_web) ||
        SendMessageW(window, WM_RYA_WEB_STATE, 0, 0)) return 12;
    SendMessageW(g_auto, BM_CLICK, 0, 0);
    if (GetPropW(window, RYA_TSF_ENABLED) || IsWindowEnabled(g_tsf)) return 13;
    if (g_enabled || IsWindowEnabled(g_web) || IsDlgButtonChecked(window, ID_WEB) ||
        SendMessageW(window, WM_RYA_WEB_STATE, 0, 0)) return 7;
    if (!example(L"Ghbdtn? vbh!\r\n🙂", g_to_ru, L"Привет, мир!\r\n🙂") ||
        !example(L"кгые", g_to_en, L"rust")) return 2;
    SendMessageW(g_mac, BM_CLICK, 0, 0);
    if (IsWindowEnabled(g_copy) || !example(L"\\|", g_to_ru, L"ёЁ")) return 3;
    SendMessageW(g_gb, BM_CLICK, 0, 0);
    return example(L"ёЭ", g_to_en, L"#@") ? 0 : 4;
}

int WINAPI wWinMain(HINSTANCE inst, HINSTANCE prev, PWSTR args, int show) {
    (void)prev;
    g_inst = inst;
    g_test = wcscmp(args, L"--self-test") == 0;
    WNDCLASSEXW wc = {0};
    wc.cbSize = sizeof(wc);
    wc.lpfnWndProc = window_proc;
    wc.hInstance = inst;
    wc.hCursor = LoadCursorW(NULL, IDC_ARROW);
    wc.hbrBackground = GetSysColorBrush(COLOR_BTNFACE);
    wc.lpszClassName = RYA_WINDOW_CLASS;
    wc.hIcon = LoadIconW(inst, MAKEINTRESOURCEW(101));
    wc.hIconSm = LoadImageW(inst, MAKEINTRESOURCEW(101), IMAGE_ICON, GetSystemMetrics(SM_CXSMICON),
                            GetSystemMetrics(SM_CYSMICON), LR_SHARED);
    if (!wc.hIcon || !wc.hIconSm || !RegisterClassExW(&wc)) return 1;
    g_dpi = GetDpiForSystem();
    HWND window = CreateWindowExW(WS_EX_CONTROLPARENT, wc.lpszClassName, L"RЯ Switch",
        WS_OVERLAPPEDWINDOW | WS_CLIPCHILDREN, CW_USEDEFAULT, CW_USEDEFAULT,
        S(840), S(528), NULL, NULL, inst, NULL);
    if (!window) return 1;
    if (g_test) {
        int code = self_test();
        DestroyWindow(window);
        return code;
    }
    ShowWindow(window, show);
    SetFocus(g_input);
    MSG msg;
    int status;
    while ((status = GetMessageW(&msg, NULL, 0, 0)) > 0) {
        if (!IsDialogMessageW(window, &msg)) {
            TranslateMessage(&msg);
            DispatchMessageW(&msg);
        }
    }
    return status < 0 ? 1 : (int)msg.wParam;
}
