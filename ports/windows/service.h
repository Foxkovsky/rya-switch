#ifndef RYA_SERVICE_H
#define RYA_SERVICE_H

#include <windows.h>
#include <msctf.h>

typedef struct {
    LANGID lang;
    GUID id;
    const WCHAR *name;
} RyaLanguage;

extern const CLSID rya_service_id;
extern const RyaLanguage rya_languages[2];

/* Implemented by the synchronous edit adapter. TRUE consumes the space. */
BOOL rya_edit_enabled(void);
void rya_cancel_pending(void);
void rya_before_key(void);
BOOL rya_space(ITfThreadMgr *mgr, TfClientId client, ITfContext *context, LANGID lang);
/* After an edit, only switch to an already enabled profile. */
HRESULT rya_switch_enabled_profile(LANGID lang);

/* Hold a module reference for each additional COM object implemented by this DLL. */
void rya_module_addref(void);
void rya_module_release(void);

/* Call on the same COM-initialized GUI thread. Enabling offers both profiles
   in Win+Space without selecting either or changing the user's default. */
HRESULT rya_enable_profiles(void);
HRESULT rya_restore_profile(void);

#endif
