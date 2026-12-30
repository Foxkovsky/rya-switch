#ifndef RYA_WEB_H
#define RYA_WEB_H
#include <windows.h>
#define WM_RYA_WEB_ERROR (WM_APP + 3)
BOOL web_start(HWND hwnd);
BOOL web_error_is_current(WPARAM id);
void web_stop(void);
#endif
