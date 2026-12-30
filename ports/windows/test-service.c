#define COBJMACROS
#define _WIN32_WINNT 0x0A00
#include <windows.h>
#include <msctf.h>
#include <stdio.h>
#define CHECK(expr) do { if (!(expr)) { fprintf(stderr,"COM check failed at %d: %s\n", __LINE__, #expr); return __LINE__; } } while(0)
typedef HRESULT (WINAPI *get_class_t)(REFCLSID,REFIID,void **);
typedef HRESULT (WINAPI *check_t)(void);
int wmain(int argc, WCHAR **argv) {
    CHECK(argc == 2);
    WCHAR path[MAX_PATH];
    DWORD len = GetFullPathNameW(argv[1], MAX_PATH, path, NULL);
    CHECK(len > 0 && len < MAX_PATH);
    CHECK(SUCCEEDED(CoInitializeEx(NULL,COINIT_APARTMENTTHREADED)));
    HMODULE module = LoadLibraryExW(path, NULL, LOAD_LIBRARY_SEARCH_DLL_LOAD_DIR | LOAD_LIBRARY_SEARCH_SYSTEM32);
    CHECK(module != NULL);
    union { FARPROC raw; get_class_t factory; check_t ready; } result;
    result.raw = GetProcAddress(module,"DllGetClassObject");
    get_class_t get_class = result.factory;
    result.raw = GetProcAddress(module,"DllCanUnloadNow");
    check_t ready = result.ready;
    CHECK(get_class && ready);
    CHECK(!GetProcAddress(module,"rya_select_profile") && !GetProcAddress(module,"rya_restore_profile"));
    CHECK(!GetProcAddress(module,"rya_enable_profiles"));
    CHECK(GetProcAddress(module,"DllRegisterServer") && GetProcAddress(module,"DllUnregisterServer"));
    CHECK(ready() == S_OK);
    CLSID cls;
    CHECK(CLSIDFromString(L"{668D9AC9-1445-4E6A-A16C-85753E655579}",&cls) == S_OK);
    IClassFactory *factory = NULL;
    CHECK(get_class(&CLSID_NULL,&IID_IClassFactory,(void **)&factory) == CLASS_E_CLASSNOTAVAILABLE && !factory);
    CHECK(get_class(&cls,&IID_ITfTextInputProcessor,(void **)&factory) == E_NOINTERFACE && !factory);
    CHECK(get_class(&cls,&IID_IClassFactory,(void **)&factory) == S_OK && factory);
    CHECK(ready() == S_FALSE);
    CHECK(IClassFactory_LockServer(factory,TRUE) == S_OK);
    IClassFactory_Release(factory);
    CHECK(ready() == S_FALSE);
    CHECK(get_class(&cls,&IID_IClassFactory,(void **)&factory) == S_OK && factory);
    CHECK(IClassFactory_LockServer(factory,FALSE) == S_OK);
    ITfTextInputProcessor *tip = NULL;
    CHECK(IClassFactory_CreateInstance(factory,NULL,&IID_ITfKeyTraceEventSink,(void **)&tip) == E_NOINTERFACE && !tip);
    CHECK(IClassFactory_CreateInstance(factory,NULL,&IID_ITfTextInputProcessor,(void **)&tip) == S_OK && tip);
    IClassFactory_Release(factory);
    CHECK(ready() == S_FALSE);
    CHECK(ITfTextInputProcessor_Activate(tip,NULL,0) == E_INVALIDARG);
    CHECK(ITfTextInputProcessor_Deactivate(tip) == S_OK);
    ITfKeyEventSink *keys = NULL;
    CHECK(ITfTextInputProcessor_QueryInterface(tip,&IID_ITfKeyEventSink,(void **)&keys) == S_OK && keys);
    IUnknown *id = NULL;
    CHECK(ITfKeyEventSink_QueryInterface(keys,&IID_IUnknown,(void **)&id) == S_OK && (void *)id == (void *)tip);
    IUnknown_Release(id);
    ITfTextInputProcessor_Release(tip);
    CHECK(ready() == S_FALSE);
    BOOL eaten = TRUE;
    CHECK(ITfKeyEventSink_OnTestKeyDown(keys,NULL,VK_SPACE,1,&eaten) == S_OK && !eaten);
    eaten = TRUE;
    CHECK(ITfKeyEventSink_OnKeyDown(keys,NULL,VK_SPACE,1,&eaten) == S_OK && !eaten);
    eaten = TRUE;
    CHECK(ITfKeyEventSink_OnTestKeyDown(keys,NULL,VK_LWIN,1,&eaten) == S_OK && !eaten);
    eaten = TRUE;
    CHECK(ITfKeyEventSink_OnTestKeyUp(keys,NULL,VK_SPACE,1,&eaten) == S_OK && !eaten);
    eaten = TRUE;
    CHECK(ITfKeyEventSink_OnKeyUp(keys,NULL,VK_SPACE,1,&eaten) == S_OK && !eaten);
    eaten = TRUE;
    CHECK(ITfKeyEventSink_OnPreservedKey(keys,NULL,&GUID_NULL,&eaten) == S_OK && !eaten);
    CHECK(ITfKeyEventSink_Release(keys) == 0);
    CHECK(ready() == S_OK);
    CHECK(FreeLibrary(module));
    CoUninitialize();
    puts("COM factory, object lifetime, exports and pass-through OK");
    return 0;
}
