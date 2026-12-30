/* Per-user TSF profile management. Shared by the GUI and native text service. */
#define COBJMACROS
#include "service.h"

#ifndef TF_IPPMF_DONTCARECURRENTINPUTLANGUAGE
#define TF_IPPMF_DONTCARECURRENTINPUTLANGUAGE 0x00000004u
#endif

const CLSID rya_service_id =
    {0x668d9ac9, 0x1445, 0x4e6a, {0xa1, 0x6c, 0x85, 0x75, 0x3e, 0x65, 0x55, 0x79}};
const RyaLanguage rya_languages[] = {
    {0x0409, {0x1bef601d, 0x472b, 0x4bec, {0x98, 0x71, 0x47, 0xed, 0x05, 0x2e, 0x6b, 0xca}},
        L"RЯ Switch (US)"},
    {0x0419, {0xf4391ffc, 0xd728, 0x423e, {0x91, 0x95, 0x02, 0x8d, 0xcb, 0xf6, 0xcc, 0x49}},
        L"RЯ Switch (ЙЦУКЕН)"}
};

/* Only the GUI owns the temporary enablement. No process-wide or desktop-wide
   activation, persisted default, or automatic choice on startup. */
static _Thread_local struct {
    TF_INPUTPROCESSORPROFILE original;
    BOOL saved;
    BOOL added[ARRAYSIZE(rya_languages)];
    BOOL busy;
} selection;

static HRESULT snapshot(ITfInputProcessorProfileMgr *mgr, TF_INPUTPROCESSORPROFILE *profile) {
    *profile = (TF_INPUTPROCESSORPROFILE){0};
    HRESULT hr = ITfInputProcessorProfileMgr_GetActiveProfile(mgr,
        &GUID_TFCAT_TIP_KEYBOARD, profile);
    if (FAILED(hr))
        return hr;
    /* With a plain keyboard TSF may report no active text processor. */
    if (hr == S_FALSE || profile->dwProfileType == TF_PROFILETYPE_KEYBOARDLAYOUT) {
        HKL layout = GetKeyboardLayout(0);
        if (!layout)
            return E_FAIL;
        *profile = (TF_INPUTPROCESSORPROFILE){
            .dwProfileType = TF_PROFILETYPE_KEYBOARDLAYOUT,
            .langid = LOWORD((UINT_PTR)layout), .hkl = layout
        };
    } else if (profile->dwProfileType != TF_PROFILETYPE_INPUTPROCESSOR) {
        return E_FAIL;
    }
    return S_OK;
}

static BOOL is_ours(const TF_INPUTPROCESSORPROFILE *profile) {
    if (profile->dwProfileType != TF_PROFILETYPE_INPUTPROCESSOR ||
        !IsEqualCLSID(&profile->clsid, &rya_service_id))
        return FALSE;
    for (size_t i = 0; i < ARRAYSIZE(rya_languages); ++i)
        if (profile->langid == rya_languages[i].lang &&
            IsEqualGUID(&profile->guidProfile, &rya_languages[i].id))
            return TRUE;
    return FALSE;
}

static HRESULT activate(ITfInputProcessorProfileMgr *mgr,
        const TF_INPUTPROCESSORPROFILE *target, DWORD flags) {
    HKL layout = target->dwProfileType == TF_PROFILETYPE_KEYBOARDLAYOUT ? target->hkl : NULL;
    return ITfInputProcessorProfileMgr_ActivateProfile(mgr, target->dwProfileType,
        target->langid, &target->clsid, &target->guidProfile, layout, flags);
}

static HRESULT select_exact(ITfInputProcessorProfiles *profiles, ITfInputProcessorProfileMgr *mgr,
        const TF_INPUTPROCESSORPROFILE *target) {
    LANGID lang;
    HRESULT hr = ITfInputProcessorProfiles_GetCurrentLanguage(profiles, &lang);
    if (hr != S_OK)
        return hr;
    if (lang != target->langid) {
        /* Ask TSF to use the intended TIP when entering the language, rather
           than activating its ordinary keyboard first. */
        if (is_ours(target)) {
            hr = activate(mgr, target, TF_IPPMF_DONTCARECURRENTINPUTLANGUAGE);
            if (hr != S_OK)
                return hr;
        }
        hr = ITfInputProcessorProfiles_ChangeCurrentLanguage(profiles, target->langid);
        if (hr != S_OK)
            return hr;
        TF_INPUTPROCESSORPROFILE current;
        if (is_ours(target) && snapshot(mgr, &current) == S_OK && is_ours(&current) &&
            current.langid == target->langid)
            return S_OK;
    }
    return activate(mgr, target, 0);
}

static HRESULT set_enabled(ITfInputProcessorProfiles *profiles, const RyaLanguage *l, BOOL enable) {
    HRESULT hr = ITfInputProcessorProfiles_EnableLanguageProfile(profiles,
        &rya_service_id, l->lang, &l->id, enable);
    if (hr != S_OK)
        return FAILED(hr) ? hr : E_FAIL;
    BOOL active = FALSE;
    hr = ITfInputProcessorProfiles_IsEnabledLanguageProfile(profiles,
        &rya_service_id, l->lang, &l->id, &active);
    if (hr != S_OK || !!active != !!enable)
        return FAILED(hr) ? hr : E_FAIL;
    return S_OK;
}

static HRESULT undo_enable(ITfInputProcessorProfiles *profiles) {
    HRESULT result = S_OK;
    for (size_t i = 0; i < ARRAYSIZE(rya_languages); ++i) {
        if (!selection.added[i])
            continue;
        HRESULT hr = set_enabled(profiles, &rya_languages[i], FALSE);
        if (hr == S_OK)
            selection.added[i] = FALSE;
        else
            result = hr;
    }
    return result;
}

static HRESULT enable(ITfInputProcessorProfiles *profiles, ITfInputProcessorProfileMgr *mgr) {
    BOOL enabled[ARRAYSIZE(rya_languages)] = {0};
    /* Verify both registrations before touching any user setting. */
    for (size_t i = 0; i < ARRAYSIZE(rya_languages); ++i) {
        const RyaLanguage *l = &rya_languages[i];
        TF_INPUTPROCESSORPROFILE registered;
        HRESULT hr = ITfInputProcessorProfileMgr_GetProfile(mgr, TF_PROFILETYPE_INPUTPROCESSOR,
            l->lang, &rya_service_id, &l->id, NULL, &registered);
        if (hr != S_OK || !is_ours(&registered) || registered.langid != l->lang)
            return FAILED(hr) ? hr : REGDB_E_CLASSNOTREG;
        hr = ITfInputProcessorProfiles_IsEnabledLanguageProfile(profiles, &rya_service_id,
            l->lang, &l->id, &enabled[i]);
        if (hr != S_OK)
            return FAILED(hr) ? hr : E_FAIL;
    }
    if (!selection.saved) {
        HRESULT hr = snapshot(mgr, &selection.original);
        if (hr != S_OK)
            return hr;
        selection.saved = TRUE;
    }
    for (size_t i = 0; i < ARRAYSIZE(rya_languages); ++i) {
        if (enabled[i])
            continue;
        selection.added[i] = TRUE;
        HRESULT hr = set_enabled(profiles, &rya_languages[i], TRUE);
        if (hr != S_OK) {
            HRESULT reverted = undo_enable(profiles);
            if (reverted == S_OK)
                selection.saved = FALSE;
            return FAILED(reverted) ? reverted : hr;
        }
    }
    return S_OK;
}

static HRESULT restore(ITfInputProcessorProfiles *profiles, ITfInputProcessorProfileMgr *mgr) {
    TF_INPUTPROCESSORPROFILE current;
    HRESULT hr = snapshot(mgr, &current);
    if (hr == S_OK && is_ours(&current) &&
        (!is_ours(&selection.original) || current.langid != selection.original.langid))
        hr = select_exact(profiles, mgr, &selection.original);
    HRESULT removed = undo_enable(profiles);
    if (removed != S_OK)
        return removed;
    if (hr == S_OK)
        selection.saved = FALSE;
    return hr == S_FALSE ? E_FAIL : hr;
}

static HRESULT switch_language(ITfInputProcessorProfiles *profiles,
        ITfInputProcessorProfileMgr *mgr, const RyaLanguage *l) {
    BOOL enabled = FALSE;
    HRESULT hr = ITfInputProcessorProfiles_IsEnabledLanguageProfile(profiles, &rya_service_id,
        l->lang, &l->id, &enabled);
    if (hr != S_OK || !enabled)
        return hr == S_OK ? S_FALSE : hr;
    TF_INPUTPROCESSORPROFILE before;
    hr = snapshot(mgr, &before);
    if (hr != S_OK || !is_ours(&before))
        return hr == S_OK ? S_FALSE : hr;
    const TF_INPUTPROCESSORPROFILE target = {
        .dwProfileType = TF_PROFILETYPE_INPUTPROCESSOR, .langid = l->lang,
        .clsid = rya_service_id, .guidProfile = l->id
    };
    hr = select_exact(profiles, mgr, &target);
    if (hr != S_OK)
        select_exact(profiles, mgr, &before);
    return hr;
}

static HRESULT change(BOOL enabling, const RyaLanguage *target) {
    if (selection.busy)
        return E_UNEXPECTED;
    selection.busy = TRUE;
    ITfInputProcessorProfiles *profiles = NULL;
    ITfInputProcessorProfileMgr *mgr = NULL;
    HRESULT hr = CoCreateInstance(&CLSID_TF_InputProcessorProfiles, NULL, CLSCTX_INPROC_SERVER,
        &IID_ITfInputProcessorProfiles, (void **)&profiles);
    if (hr == S_OK) {
        hr = ITfInputProcessorProfiles_QueryInterface(profiles,
            &IID_ITfInputProcessorProfileMgr, (void **)&mgr);
        if (hr == S_OK) {
            if (target)
                hr = switch_language(profiles, mgr, target);
            else if (enabling)
                hr = enable(profiles, mgr);
            else
                hr = restore(profiles, mgr);
            ITfInputProcessorProfileMgr_Release(mgr);
        }
        ITfInputProcessorProfiles_Release(profiles);
    }
    selection.busy = FALSE;
    return hr;
}

HRESULT rya_switch_enabled_profile(LANGID lang) {
    for (size_t i = 0; i < ARRAYSIZE(rya_languages); ++i)
        if (rya_languages[i].lang == lang)
            return change(FALSE, &rya_languages[i]);
    return E_INVALIDARG;
}

HRESULT rya_enable_profiles(void) {
    return change(TRUE, NULL);
}

HRESULT rya_restore_profile(void) {
    return selection.saved ? change(FALSE, NULL) : S_FALSE;
}
