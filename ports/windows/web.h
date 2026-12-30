#ifndef RYA_WEB_H
#define RYA_WEB_H
#include <windows.h>
#define RYA_WINDOW_CLASS L"RyaSwitchWnd"
// No pointers or text cross this boundary, only a permission generation.
#define RYA_TSF_ENABLED L"RyaSwitch.Tsf.OptIn"
#define WM_RYA_WEB_STATE (WM_APP + 3)
#endif
