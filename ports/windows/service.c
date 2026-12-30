/* Opt-in native TSF keyboard profiles. No hooks or text outside a
   bounded edit transaction. Registration alone neither enables nor selects a profile. */
#define COBJMACROS
#include "service.h"
#include <strsafe.h>

static HMODULE module;
static LONG references;

BOOL WINAPI DllMain(HINSTANCE dll, DWORD reason, void *reserved) {
    (void)reserved;
    if (reason == DLL_PROCESS_ATTACH)
        module = dll;
    return TRUE;
}

void rya_module_addref(void) { InterlockedIncrement(&references); }
void rya_module_release(void) { InterlockedDecrement(&references); }

__declspec(dllexport) HRESULT WINAPI DllCanUnloadNow(void) {
    return InterlockedCompareExchange(&references, 0, 0) ? S_FALSE : S_OK;
}

typedef struct {
    ITfTextInputProcessor processor;
    ITfKeyEventSink sink;
    LONG refs;
    ITfThreadMgr *mgr;
    ITfThreadMgrEx *extended;
    ITfKeystrokeMgr *keys;
    ITfInputProcessorProfiles *profiles;
    TfClientId client;
    BOOL editing;
} Service;

static ULONG WINAPI service_addref(ITfTextInputProcessor *self) {
    Service *s = CONTAINING_RECORD(self, Service, processor);
    return InterlockedIncrement(&s->refs);
}

static ULONG WINAPI service_release(ITfTextInputProcessor *self) {
    Service *s = CONTAINING_RECORD(self, Service, processor);
    LONG refs = InterlockedDecrement(&s->refs);
    if (!refs) {
        /* TSF owns a sink reference until Deactivate unadvises it. */
        HeapFree(GetProcessHeap(), 0, s);
        rya_module_release();
    }
    return refs;
}

static HRESULT WINAPI service_query(ITfTextInputProcessor *self, REFIID iid, void **out) {
    if (!out)
        return E_POINTER;
    Service *s = CONTAINING_RECORD(self, Service, processor);
    *out = NULL;
    if (IsEqualIID(iid, &IID_IUnknown) || IsEqualIID(iid, &IID_ITfTextInputProcessor))
        *out = self;
    else if (IsEqualIID(iid, &IID_ITfKeyEventSink))
        *out = &s->sink;
    else
        return E_NOINTERFACE;
    service_addref(self);
    return S_OK;
}

static HRESULT WINAPI sink_query(ITfKeyEventSink *self, REFIID iid, void **out) {
    return service_query(&CONTAINING_RECORD(self, Service, sink)->processor, iid, out);
}

static ULONG WINAPI sink_addref(ITfKeyEventSink *self) {
    return service_addref(&CONTAINING_RECORD(self, Service, sink)->processor);
}

static ULONG WINAPI sink_release(ITfKeyEventSink *self) {
    return service_release(&CONTAINING_RECORD(self, Service, sink)->processor);
}

static BOOL ordinary_process(void) {
    HANDLE token;
    TOKEN_ELEVATION elevation;
    DWORD size;
    if (!OpenProcessToken(GetCurrentProcess(), TOKEN_QUERY, &token)) return FALSE;
    BOOL ok = GetTokenInformation(token, TokenElevation, &elevation, sizeof(elevation), &size);
    CloseHandle(token);
    return ok && !elevation.TokenIsElevated;
}

static BOOL interactive(ITfThreadMgrEx *mgr) {
    USEROBJECTFLAGS station;
    DWORD flags = 0;
    return mgr && ITfThreadMgrEx_GetActiveFlags(mgr, &flags) == S_OK &&
        !(flags & (TF_TMF_SECUREMODE | TF_TMF_CONSOLE | TF_TMF_COMLESS |
            TF_TMF_NOACTIVATETIP | TF_TMF_WOW16 | TF_TMF_UIELEMENTENABLEDONLY)) &&
        GetUserObjectInformationW(GetProcessWindowStation(), UOI_FLAGS, &station,
            sizeof(station), NULL) && (station.dwFlags & WSF_VISIBLE);
}

static HRESULT WINAPI deactivate(ITfTextInputProcessor *self) {
    Service *s = CONTAINING_RECORD(self, Service, processor);
    if (!s->mgr)
        return S_OK;
    rya_cancel_pending();
    service_addref(self);
    ITfThreadMgr *mgr = s->mgr;
    ITfKeystrokeMgr *keys = s->keys;
    ITfThreadMgrEx *extended = s->extended;
    ITfInputProcessorProfiles *profiles = s->profiles;
    s->mgr = NULL;
    s->keys = NULL;
    s->extended = NULL;
    s->profiles = NULL;
    HRESULT hr = ITfKeystrokeMgr_UnadviseKeyEventSink(keys, s->client);
    ITfKeystrokeMgr_Release(keys);
    ITfThreadMgrEx_Release(extended);
    ITfInputProcessorProfiles_Release(profiles);
    ITfThreadMgr_Release(mgr);
    service_release(self);
    return hr;
}

static HRESULT WINAPI activate(ITfTextInputProcessor *self, ITfThreadMgr *mgr, TfClientId client) {
    Service *s = CONTAINING_RECORD(self, Service, processor);
    if (!mgr || !client)
        return E_INVALIDARG;
    if (s->mgr)
        return E_UNEXPECTED;
    ITfThreadMgrEx *extended = NULL;
    ITfKeystrokeMgr *keys = NULL;
    ITfInputProcessorProfiles *profiles = NULL;
    HRESULT hr = ITfThreadMgr_QueryInterface(mgr, &IID_ITfThreadMgrEx, (void **)&extended);
    if (hr == S_OK && (!interactive(extended) || !ordinary_process()))
        hr = E_ACCESSDENIED;
    if (hr == S_OK)
        hr = ITfThreadMgr_QueryInterface(mgr, &IID_ITfKeystrokeMgr, (void **)&keys);
    if (hr == S_OK)
        hr = CoCreateInstance(&CLSID_TF_InputProcessorProfiles, NULL, CLSCTX_INPROC_SERVER,
            &IID_ITfInputProcessorProfiles, (void **)&profiles);
    if (hr == S_OK)
        hr = ITfKeystrokeMgr_AdviseKeyEventSink(keys, client, &s->sink, TRUE);
    if (hr != S_OK) {
        if (profiles) ITfInputProcessorProfiles_Release(profiles);
        if (keys) ITfKeystrokeMgr_Release(keys);
        if (extended) ITfThreadMgrEx_Release(extended);
        return hr;
    }
    ITfThreadMgr_AddRef(mgr);
    s->mgr = mgr;
    s->client = client;
    s->keys = keys;
    s->extended = extended;
    s->profiles = profiles;
    return S_OK;
}

static HRESULT WINAPI focus(ITfKeyEventSink *self, BOOL foreground) {
    (void)self;
    if (!foreground) rya_cancel_pending();
    return S_OK;
}

static LANGID space_language(Service *s, ITfContext *context, WPARAM key, LPARAM flags) {
    /* Previous state, Alt context, release or more than one repetition. */
    if (key != VK_SPACE || !context || !s->mgr || s->editing ||
        (flags & 0xe0000000u) || LOWORD(flags) != 1)
        return 0;
    if ((GetKeyState(VK_CONTROL) | GetKeyState(VK_MENU) | GetKeyState(VK_SHIFT) |
         GetKeyState(VK_LWIN) | GetKeyState(VK_RWIN)) & 0x8000)
        return 0;
    if (!interactive(s->extended) || !rya_edit_enabled() || !s->profiles)
        return 0;
    /* Windows can change between profiles without recreating the processor. */
    LANGID lang = 0;
    GUID id;
    if (ITfInputProcessorProfiles_GetActiveLanguageProfile(s->profiles, &rya_service_id,
            &lang, &id) != S_OK)
        return 0;
    for (size_t i = 0; i < ARRAYSIZE(rya_languages); ++i)
        if (lang == rya_languages[i].lang && IsEqualGUID(&id, &rya_languages[i].id))
            return lang;
    return 0;
}

static HRESULT WINAPI test_down(ITfKeyEventSink *self, ITfContext *context,
        WPARAM key, LPARAM flags, BOOL *eaten) {
    if (!eaten)
        return E_POINTER;
    // A following key invalidates the old range, even if the client has
    // not yet delivered a new caret position. Never retain the key.
    rya_before_key();
    *eaten = space_language(CONTAINING_RECORD(self, Service, sink), context, key, flags) != 0;
    return S_OK;
}

static HRESULT WINAPI key_down(ITfKeyEventSink *self, ITfContext *context,
        WPARAM key, LPARAM flags, BOOL *eaten) {
    if (!eaten)
        return E_POINTER;
    *eaten = FALSE;
    rya_before_key();
    Service *s = CONTAINING_RECORD(self, Service, sink);
    LANGID lang = space_language(s, context, key, flags);
    if (lang && s->mgr) {
        /* A synchronous edit can indirectly deactivate this service. */
        sink_addref(self);
        ITfThreadMgr *mgr = s->mgr;
        ITfThreadMgr_AddRef(mgr);
        s->editing = TRUE;
        *eaten = rya_space(mgr, s->client, context, lang);
        s->editing = FALSE;
        ITfThreadMgr_Release(mgr);
        sink_release(self);
    }
    return S_OK;
}

static HRESULT WINAPI key_up(ITfKeyEventSink *self, ITfContext *context,
        WPARAM key, LPARAM flags, BOOL *eaten) {
    (void)self;
    (void)context;
    (void)key;
    (void)flags;
    if (!eaten)
        return E_POINTER;
    *eaten = FALSE;
    return S_OK;
}

static HRESULT WINAPI preserved(ITfKeyEventSink *self, ITfContext *context,
        REFGUID id, BOOL *eaten) {
    (void)id;
    return key_up(self, context, 0, 0, eaten);
}

static ITfTextInputProcessorVtbl processor_vtable = {
    service_query, service_addref, service_release, activate, deactivate
};
static ITfKeyEventSinkVtbl sink_vtable = {
    sink_query, sink_addref, sink_release, focus, test_down, key_up, key_down, key_up, preserved
};

/* The factory has static storage. Count its outstanding references and explicit
   server locks together with the live COM objects for DllCanUnloadNow. */
static ULONG WINAPI factory_addref(IClassFactory *self) {
    (void)self;
    return InterlockedIncrement(&references);
}

static ULONG WINAPI factory_release(IClassFactory *self) {
    (void)self;
    return InterlockedDecrement(&references);
}

static HRESULT WINAPI factory_query(IClassFactory *self, REFIID iid, void **out) {
    if (!out)
        return E_POINTER;
    *out = NULL;
    if (!IsEqualIID(iid, &IID_IUnknown) && !IsEqualIID(iid, &IID_IClassFactory))
        return E_NOINTERFACE;
    *out = self;
    factory_addref(self);
    return S_OK;
}

static HRESULT WINAPI create(IClassFactory *self, IUnknown *outer, REFIID iid, void **out) {
    (void)self;
    if (!out)
        return E_POINTER;
    *out = NULL;
    if (outer)
        return CLASS_E_NOAGGREGATION;
    Service *s = HeapAlloc(GetProcessHeap(), HEAP_ZERO_MEMORY, sizeof(*s));
    if (!s)
        return E_OUTOFMEMORY;
    rya_module_addref();
    s->processor.lpVtbl = &processor_vtable;
    s->sink.lpVtbl = &sink_vtable;
    s->refs = 1;
    HRESULT hr = service_query(&s->processor, iid, out);
    service_release(&s->processor);
    return hr;
}

static HRESULT WINAPI lock_server(IClassFactory *self, BOOL lock) {
    (void)self;
    if (lock) rya_module_addref();
    else rya_module_release();
    return S_OK;
}

static IClassFactoryVtbl factory_vtable = {
    factory_query, factory_addref, factory_release, create, lock_server
};
static IClassFactory factory = {&factory_vtable};

__declspec(dllexport) HRESULT WINAPI DllGetClassObject(REFCLSID clsid, REFIID iid, void **out) {
    if (!out)
        return E_POINTER;
    *out = NULL;
    if (!IsEqualCLSID(clsid, &rya_service_id))
        return CLASS_E_CLASSNOTAVAILABLE;
    return factory_query(&factory, iid, out);
}

/* Machine-wide TSF registration (64-bit regsvr32). Do not take ownership of
   an existing COM class pointing at another installation. */
static HRESULT register_class(const WCHAR *key, const WCHAR *path, BOOL *created) {
    DWORD disposition;
    HKEY cls, server;
    LONG err = RegCreateKeyExW(HKEY_LOCAL_MACHINE, key, 0, NULL, 0,
        KEY_READ | KEY_WRITE, NULL, &cls, &disposition);
    if (err)
        return HRESULT_FROM_WIN32(err);
    *created = disposition == REG_CREATED_NEW_KEY;
    if (!*created) {
        WCHAR previous[MAX_PATH];
        DWORD size = sizeof(previous);
        err = RegGetValueW(cls, L"InprocServer32", NULL, RRF_RT_REG_SZ,
            NULL, previous, &size);
        if (!err && lstrcmpiW(path, previous))
            err = ERROR_ALREADY_EXISTS;
    }
    if (!err)
        err = RegCreateKeyExW(cls, L"InprocServer32", 0, NULL, 0, KEY_WRITE,
            NULL, &server, NULL);
    if (!err) {
        err = RegSetValueExW(server, NULL, 0, REG_SZ, (const BYTE *)path,
            (DWORD)((wcslen(path) + 1) * sizeof(WCHAR)));
        if (!err)
            err = RegSetValueExW(server, L"ThreadingModel", 0, REG_SZ,
                (const BYTE *)L"Apartment", sizeof(L"Apartment"));
        RegCloseKey(server);
    }
    RegCloseKey(cls);
    return HRESULT_FROM_WIN32(err);
}

static HRESULT unregister_class(const WCHAR *key) {
    LONG err = RegDeleteTreeW(HKEY_LOCAL_MACHINE, key);
    return err == ERROR_FILE_NOT_FOUND ? S_OK : HRESULT_FROM_WIN32(err);
}

static HRESULT configure(BOOL install) {
    WCHAR path[MAX_PATH], id[39], key[96];
    DWORD length = GetModuleFileNameW(module, path, ARRAYSIZE(path));
    if (!length || length == ARRAYSIZE(path))
        return HRESULT_FROM_WIN32(ERROR_BAD_PATHNAME);
    if (!StringFromGUID2(&rya_service_id, id, ARRAYSIZE(id)) ||
        FAILED(StringCchPrintfW(key, ARRAYSIZE(key), L"Software\\Classes\\CLSID\\%ls", id)))
        return E_FAIL;
    if (!install) {
        WCHAR previous[MAX_PATH];
        DWORD size = sizeof(previous);
        WCHAR server[128];
        if (FAILED(StringCchPrintfW(server, ARRAYSIZE(server), L"%ls\\InprocServer32", key)))
            return E_FAIL;
        LONG err = RegGetValueW(HKEY_LOCAL_MACHINE, server, NULL, RRF_RT_REG_SZ,
            NULL, previous, &size);
        if (err == ERROR_FILE_NOT_FOUND || err == ERROR_PATH_NOT_FOUND)
            return S_OK;
        if (err)
            return HRESULT_FROM_WIN32(err);
        if (lstrcmpiW(path, previous))
            return HRESULT_FROM_WIN32(ERROR_BAD_PATHNAME);
    }
    ITfInputProcessorProfileMgr *mgr = NULL;
    ITfCategoryMgr *categories = NULL;
    HRESULT hr = CoCreateInstance(&CLSID_TF_InputProcessorProfiles, NULL, CLSCTX_INPROC_SERVER,
        &IID_ITfInputProcessorProfileMgr, (void **)&mgr);
    if (FAILED(hr))
        return hr;
    hr = CoCreateInstance(&CLSID_TF_CategoryMgr, NULL, CLSCTX_INPROC_SERVER,
        &IID_ITfCategoryMgr, (void **)&categories);
    if (FAILED(hr)) {
        ITfInputProcessorProfileMgr_Release(mgr);
        return hr;
    }
    if (install) {
        BOOL created = FALSE;
        hr = register_class(key, path, &created);
        size_t count = 0;
        while (hr == S_OK && count < ARRAYSIZE(rya_languages)) {
            const RyaLanguage *l = &rya_languages[count];
            /* No substitute HKL, no system default, no implicit activation. */
            hr = ITfInputProcessorProfileMgr_RegisterProfile(mgr, &rya_service_id, l->lang,
                &l->id, l->name, (ULONG)wcslen(l->name), path, length, 0, NULL, 0,
                FALSE, 0);
            if (hr == S_OK)
                ++count;
        }
        if (hr == S_OK)
            hr = ITfCategoryMgr_RegisterCategory(categories, &rya_service_id,
                &GUID_TFCAT_TIP_KEYBOARD, &rya_service_id);
        if (hr != S_OK && created) {
            while (count) {
                const RyaLanguage *l = &rya_languages[--count];
                ITfInputProcessorProfileMgr_UnregisterProfile(mgr, &rya_service_id,
                    l->lang, &l->id, 0);
            }
            unregister_class(key);
        }
    } else {
        hr = ITfCategoryMgr_UnregisterCategory(categories, &rya_service_id,
            &GUID_TFCAT_TIP_KEYBOARD, &rya_service_id);
        for (size_t i = 0; i < ARRAYSIZE(rya_languages); ++i) {
            const RyaLanguage *l = &rya_languages[i];
            HRESULT removed = ITfInputProcessorProfileMgr_UnregisterProfile(mgr,
                &rya_service_id, l->lang, &l->id, 0);
            if (FAILED(removed) && SUCCEEDED(hr))
                hr = removed;
        }
        if (SUCCEEDED(hr))
            hr = unregister_class(key);
    }
    ITfCategoryMgr_Release(categories);
    ITfInputProcessorProfileMgr_Release(mgr);
    return hr == S_FALSE ? E_FAIL : hr;
}

static HRESULT registration(BOOL install) {
    HRESULT init = CoInitializeEx(NULL, COINIT_APARTMENTTHREADED);
    if (FAILED(init) && init != RPC_E_CHANGED_MODE)
        return init;
    HRESULT hr = configure(install);
    if (SUCCEEDED(init))
        CoUninitialize();
    return hr;
}

__declspec(dllexport) HRESULT WINAPI DllRegisterServer(void) { return registration(TRUE); }
__declspec(dllexport) HRESULT WINAPI DllUnregisterServer(void) { return registration(FALSE); }
