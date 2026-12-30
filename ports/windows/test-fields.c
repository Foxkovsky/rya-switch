// Cross-process smoke test for an isolated Windows test desktop.
// The child owns all fields. Only fixed scenario IDs cross the test protocol.
#define WIN32_LEAN_AND_MEAN
#include <windows.h>
#include <stdio.h>
#include <wchar.h>
#include "auto.h"

enum { US = 0x0409, RU = 0x0419 };
enum { EDIT_BOX = 101, RICH_BOX, SINGLE_BOX, SCROLL_BOX, FIXED_BOX, MASKED_BOX, OTHER_BOX };
enum { EXISTING, FORWARD, REVERSE, PASSWORD, READ_ONLY, SELECTION,
       MIDDLE, SHORT_INSERT, FOCUS_LOSS, FIXED_HEIGHT, STOPPED };
enum { PREPARE = WM_APP + 1, SPACE, UNDO_EDIT, VERIFY };
enum { BAD_TEXT = 2, BAD_CARET, BAD_FOCUS, BAD_LAYOUT, PASSWORD_READ };
static const wchar_t fixture_class[] = L"RyaFieldFixture";
static HWND field;
static unsigned changes, baseline, password_reads;
static WNDPROC original[MASKED_BOX - EDIT_BOX + 1];
static BOOL watch_password, move_on_select;
static int scenario;

// Only controls created by this fixture are subclassed. Count requests, never
// inspect the data passed to an edit control's read operations.
static LRESULT CALLBACK observe_edit(HWND box, UINT msg, WPARAM wp, LPARAM lp) {
    int id = GetDlgCtrlID(box);
    if (id < EDIT_BOX || id > MASKED_BOX) return DefWindowProcW(box, msg, wp, lp);
    if (id == MASKED_BOX && watch_password && (msg == EM_GETLINE || msg == WM_GETTEXT))
        ++password_reads;
    LRESULT result = CallWindowProcW(original[id - EDIT_BOX], box, msg, wp, lp);
    if (move_on_select && box == field && msg == EM_SETSEL &&
        wp == 0 && (lp == 6 || lp == 7)) {
        // Simulate a focus change *during* the adapter's synchronous selection.
        move_on_select = FALSE;
        SetFocus(GetDlgItem(GetParent(box), OTHER_BOX));
    }
    return result;
}

static HKL layout_for(WORD lang, BOOL print) {
    HKL list[64], match = NULL;
    int count = GetKeyboardLayoutList(64, list);
    if (print) printf("GetKeyboardLayoutList(%d):", count);
    for (int i = 0; i < count; ++i) {
        if (print) printf(" %p", (void *)list[i]);
        if ((DWORD)(ULONG_PTR)list[i] == (DWORD)MAKELONG(lang, lang)) match = list[i];
    }
    if (print) puts("");
    return match;
}

static void title_for(wchar_t *title, DWORD pid) {
    swprintf(title, 64, L"Rya test fields %lu", pid);
}

static LRESULT CALLBACK fixture_proc(HWND win, UINT msg, WPARAM wp, LPARAM lp) {
    switch (msg) {
    case WM_COMMAND:
        if ((HWND)lp == field && HIWORD(wp) == EN_CHANGE) ++changes;
        return 0;
    case PREPARE: {
        if (wp < EDIT_BOX || wp > MASKED_BOX || lp < EXISTING || lp > STOPPED) return 0;
        watch_password = move_on_select = FALSE;
        password_reads = 0;
        field = GetDlgItem(win, (int)wp);
        scenario = (int)lp;
        WORD language = scenario == REVERSE ? RU : US;
        HKL layout = layout_for(language, FALSE);
        if (!field || !layout) return BAD_LAYOUT;
        const wchar_t *initial = scenario == MIDDLE ? L"start ghbdtnend" :
                                 scenario == SHORT_INSERT ? L"ghbdt" :
                                 scenario == EXISTING ? L"ghbdtn " :
                                 scenario == REVERSE ? L"руддщ" : L"ghbdtn";
        size_t caret = scenario == MIDDLE ? wcslen(L"start ghbdtn") : wcslen(initial);
        if (scenario == FOCUS_LOSS && !SetWindowTextW(GetDlgItem(win, OTHER_BOX), L"other"))
            return BAD_TEXT;
        SendMessageW(field, EM_SETREADONLY, FALSE, 0);
        if (!SetWindowTextW(field, initial)) return BAD_TEXT;
        SetForegroundWindow(win);
        SetFocus(field);
        ActivateKeyboardLayout(layout, 0);
        if (GetKeyboardLayout(0) != layout) return BAD_LAYOUT;
        SendMessageW(field, EM_SETSEL, caret, caret);
        SendMessageW(field, EM_EMPTYUNDOBUFFER, 0, 0);
        watch_password = scenario == PASSWORD;
        return GetFocus() == field ? 1 : BAD_FOCUS;
    }
    case SPACE:
        if (!field || GetFocus() != field) return BAD_FOCUS;
        watch_password = FALSE;
        if (scenario == SHORT_INSERT)
            SendMessageW(field, EM_REPLACESEL, TRUE, (LPARAM)L"n ");
        else
            SendMessageW(field, WM_CHAR, L' ', 1);
        if (scenario == READ_ONLY && !SendMessageW(field, EM_SETREADONLY, TRUE, 0)) return 0;
        if (scenario == SELECTION) SendMessageW(field, EM_SETSEL, 1, 4);
        baseline = changes;
        watch_password = scenario == PASSWORD;
        move_on_select = scenario == FOCUS_LOSS;
        return 1;
    case UNDO_EDIT:
        return field && SendMessageW(field, EM_CANUNDO, 0, 0) &&
               SendMessageW(field, EM_UNDO, 0, 0);
    case VERIFY: {
        watch_password = FALSE;
        if (scenario == FOCUS_LOSS) {
            HWND other = GetDlgItem(win, OTHER_BOX);
            wchar_t untouched[32];
            if (move_on_select || GetFocus() != other) return BAD_FOCUS;
            if (!GetWindowTextW(other, untouched, 32) || wcscmp(untouched, L"other")) return BAD_TEXT;
        } else if (!field || GetFocus() != field) return BAD_FOCUS;
        BOOL undo = (BOOL)wp;
        const wchar_t *expected = scenario == MIDDLE ? L"start привет end" :
                                  scenario == REVERSE ? L"hello " :
                                  scenario == FORWARD && !undo ? L"привет " : L"ghbdtn ";
        if (scenario == PASSWORD) {
            // Do not request the text of even this synthetic password field.
            if (password_reads) return PASSWORD_READ;
            if (changes != baseline) return BAD_TEXT;
        } else {
            wchar_t text[32] = {0};
            if (!GetWindowTextW(field, text, 32) || wcscmp(text, expected)) return BAD_TEXT;
        }
        if (!undo) {
            DWORD begin = 0, end = 0;
            SendMessageW(field, EM_GETSEL, (WPARAM)&begin, (LPARAM)&end);
            size_t caret = scenario == MIDDLE ? wcslen(L"start привет ") : wcslen(expected);
            if (scenario == SELECTION ? (begin != 1 || end != 4) :
                (begin != caret || end != begin)) return BAD_CARET;
            WORD wanted = scenario == FORWARD || scenario == MIDDLE ? RU : US;
            if (LOWORD((ULONG_PTR)GetKeyboardLayout(0)) != wanted) return BAD_LAYOUT;
        }
        return 1;
    }
    case WM_TIMER:
        DestroyWindow(win);
        return 0;
    case WM_DESTROY:
        PostQuitMessage(0);
        return 0;
    }
    return DefWindowProcW(win, msg, wp, lp);
}

static int fixture(void) {
    wchar_t title[64];
    title_for(title, GetCurrentProcessId());
    WNDCLASSW cls = {0};
    cls.hInstance = GetModuleHandleW(NULL);
    cls.lpfnWndProc = fixture_proc;
    cls.lpszClassName = fixture_class;
    if (!RegisterClassW(&cls) || !LoadLibraryExW(L"Msftedit.dll", NULL, LOAD_LIBRARY_SEARCH_SYSTEM32))
        return 2;
    HWND win = CreateWindowW(fixture_class, title, WS_OVERLAPPEDWINDOW,
                             20, 20, 520, 530, NULL, NULL, cls.hInstance, NULL);
    if (!win) return 3;
    for (int id = EDIT_BOX; id <= OTHER_BOX; ++id) {
        DWORD mode = id == MASKED_BOX ? ES_PASSWORD : id == SINGLE_BOX ? ES_AUTOHSCROLL :
                     id == SCROLL_BOX ? ES_MULTILINE | WS_VSCROLL :
                     id == FIXED_BOX ? ES_MULTILINE : ES_MULTILINE | ES_AUTOVSCROLL;
        HWND box = CreateWindowW(id == RICH_BOX ? L"RICHEDIT50W" : L"EDIT", L"",
                           WS_CHILD | WS_VISIBLE | WS_BORDER | mode,
                           8, 8 + (id - EDIT_BOX) * 65, 480, 58, win,
                           (HMENU)(INT_PTR)id, cls.hInstance, NULL);
        if (!box) return 4;
        if (id != OTHER_BOX) {
            original[id - EDIT_BOX] = (WNDPROC)SetWindowLongPtrW(box, GWLP_WNDPROC,
                                                                  (LONG_PTR)observe_edit);
            if (!original[id - EDIT_BOX]) return 4;
        }
    }
    if (!SetTimer(win, 1, 45000, NULL)) return 5;
    ShowWindow(win, SW_SHOW);
    SetForegroundWindow(win);
    MSG msg;
    int result;
    while ((result = GetMessageW(&msg, NULL, 0, 0)) > 0) {
        TranslateMessage(&msg);
        DispatchMessageW(&msg);
    }
    return result < 0;
}

static PROCESS_INFORMATION child;
static HWND root;
static BOOL running;

static BOOL owned(HWND win) {
    DWORD pid;
    return win && GetWindowThreadProcessId(win, &pid) == child.dwThreadId &&
           pid == child.dwProcessId && WaitForSingleObject(child.hProcess, 0) == WAIT_TIMEOUT;
}

static BOOL send_test(UINT msg, WPARAM wp, LPARAM lp) {
    DWORD_PTR result = 0;
    if (owned(root) && SendMessageTimeoutW(root, msg, wp, lp, SMTO_ABORTIFHUNG | SMTO_BLOCK,
                                           1500, &result) && result == 1) return TRUE;
    printf("fixture step %u failed, result %lu (2=text 3=caret 4=focus 5=layout 6=password read)\n",
           msg - WM_APP, (unsigned long)result);
    return FALSE;
}

static BOOL observed(HWND target, int ticks) {
    for (int i = 0; i < ticks; ++i) {
        GUITHREADINFO gui = {0};
        gui.cbSize = sizeof(gui);
        if (!owned(root) || !owned(target) || GetForegroundWindow() != root ||
            !GetGUIThreadInfo(child.dwThreadId, &gui) || gui.hwndFocus != target) {
            puts("LIMIT: no active focus on the test desktop");
            return FALSE;
        }
        if (running) rya_tick();
        Sleep(45);
    }
    return TRUE;
}

static BOOL run_case(int id, int test) {
    const char *names[] = {"existing", "EN to RU", "RU to EN", "password",
                           "read-only", "selection", "middle of line", "two-unit insert",
                           "focus during selection", "fixed multiline", "pause and restart"};
    printf("%s %s: ", id == RICH_BOX ? "RichEdit" :
           id == SCROLL_BOX ? "scroll Edit" : id == SINGLE_BOX ? "single Edit" : "Edit", names[test]);
    if (!send_test(PREPARE, id, test)) return FALSE;
    HWND target = GetDlgItem(root, id);
    if (!observed(target, 1)) return FALSE;
    if (!running && !(running = rya_start())) return FALSE;
    if (!observed(target, 4)) return FALSE;
    if (test == STOPPED) {
        rya_stop();
        running = FALSE;
    }
    if (test != EXISTING && !send_test(SPACE, 0, 0)) return FALSE;
    if (test == FOCUS_LOSS) {
        if (!observed(target, 1)) return FALSE;
        target = GetDlgItem(root, OTHER_BOX);
    }
    if (!observed(target, 10) || !send_test(VERIFY, FALSE, 0)) return FALSE;
    if (test == FORWARD && (!send_test(UNDO_EDIT, 0, 0) || !observed(target, 6) ||
                            !send_test(VERIFY, TRUE, 0))) return FALSE;
    if (test == STOPPED) {
        running = rya_start();
        if (!running || !observed(target, 6) || !send_test(VERIFY, FALSE, 0)) return FALSE;
    }
    puts("OK");
    return TRUE;
}

int wmain(int argc, wchar_t **argv) {
    if (argc == 2 && !wcscmp(argv[1], L"--fixture")) return fixture();
    setvbuf(stdout, NULL, _IONBF, 0);
    if (!layout_for(US, TRUE) || !layout_for(RU, FALSE)) {
        puts("LIMIT: loaded US 0409 and RU 0419 layouts required");
        return 2;
    }
    wchar_t exe[MAX_PATH], command[] = L"test-fields.exe --fixture", title[64];
    DWORD size = GetModuleFileNameW(NULL, exe, MAX_PATH);
    STARTUPINFOW startup = {0};
    startup.cb = sizeof(startup);
    if (!size || size >= MAX_PATH ||
        !CreateProcessW(exe, command, NULL, NULL, FALSE, CREATE_NO_WINDOW,
                        NULL, NULL, &startup, &child)) return 3;
    title_for(title, child.dwProcessId);
    // A console-subsystem child can create its top-level window well before
    // Msftedit finishes creating all fields. Wait for the complete fixture.
    for (int i = 0; i < 150; ++i) {
        if (WaitForSingleObject(child.hProcess, 30) != WAIT_TIMEOUT) break;
        root = FindWindowW(fixture_class, title);
        if (owned(root) && IsWindowVisible(root) && owned(GetDlgItem(root, OTHER_BOX))) break;
    }
    int errors = 0;
    if (!owned(root) || !IsWindowVisible(root) || !owned(GetDlgItem(root, OTHER_BOX))) {
        puts("LIMIT: test window is unavailable");
        ++errors;
    } else {
        for (int id = EDIT_BOX; id <= RICH_BOX; ++id) {
            for (int test = EXISTING; test <= STOPPED; ++test) {
                if (test == FIXED_HEIGHT) {
                    if (id == EDIT_BOX && !run_case(FIXED_BOX, FIXED_HEIGHT)) ++errors;
                    continue;
                }
                if (test == PASSWORD && id == RICH_BOX) continue;
                if (!run_case(test == PASSWORD ? MASKED_BOX : id, test)) ++errors;
            }
        }
        if (!run_case(SCROLL_BOX, FORWARD)) ++errors;
        if (!run_case(SINGLE_BOX, FORWARD)) ++errors;
        if (!run_case(SINGLE_BOX, REVERSE)) ++errors;
    }
    if (running) rya_stop();
    if (owned(root)) PostMessageW(root, WM_CLOSE, 0, 0);
    if (WaitForSingleObject(child.hProcess, 2000) != WAIT_OBJECT_0) ++errors;
    CloseHandle(child.hThread);
    CloseHandle(child.hProcess);
    printf("Failed scenarios: %d\n", errors);
    return errors ? 1 : 0;
}
