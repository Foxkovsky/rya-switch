#define COBJMACROS
#include <windows.h>
#include <objbase.h>
#include <initguid.h>
#include <spellcheck.h>
#include "spell.h"

static _Thread_local ISpellChecker *g_checker[2];
static _Thread_local int g_ready;

void spell_stop(void) {
    for (int i = 0; i < 2; ++i) {
        if (g_checker[i]) {
            ISpellChecker_Release(g_checker[i]);
            g_checker[i] = NULL;
        }
    }
    g_ready = 0;
}

/* Returns 0 if at least one language checker is ready, -1 otherwise. */
int spell_start(void) {
    if (g_ready)
        return 0;

    ISpellCheckerFactory *factory = NULL;
    if (FAILED(CoCreateInstance(&CLSID_SpellCheckerFactory, NULL,
            CLSCTX_INPROC_SERVER, &IID_ISpellCheckerFactory,
            (void **)&factory)) || !factory) {
        return -1;
    }

    static const WCHAR *const tags[2] = { L"en-US", L"ru-RU" };
    for (int i = 0; i < 2; ++i) {
        BOOL supported = FALSE;
        ISpellChecker *checker = NULL;
        if (SUCCEEDED(ISpellCheckerFactory_IsSupported(factory, tags[i], &supported)) &&
            supported &&
            SUCCEEDED(ISpellCheckerFactory_CreateSpellChecker(factory, tags[i], &checker)) &&
            checker) {
            g_checker[i] = checker;
        } else if (checker) {
            ISpellChecker_Release(checker);
        }
    }

    ISpellCheckerFactory_Release(factory);
    if (!g_checker[0] && !g_checker[1])
        return -1;
    g_ready = 1;
    return 0;
}

int spell_known(const uint16_t *word, int ru) {
    if (!word || !*word)
        return -1;

    ISpellChecker *checker = g_checker[ru ? 1 : 0];
    if (!checker)
        return -1;

    IEnumSpellingError *errors = NULL;
    HRESULT hr = ISpellChecker_Check(checker, word, &errors);
    if (FAILED(hr) || !errors) {
        if (errors)
            IEnumSpellingError_Release(errors);
        return -1;
    }

    ISpellingError *error = NULL;
    hr = IEnumSpellingError_Next(errors, &error);
    int result;
    if (hr == S_FALSE && !error)
        result = 1;
    else if (hr == S_OK && error)
        result = 0;
    else
        result = -1;

    if (error)
        ISpellingError_Release(error);
    IEnumSpellingError_Release(errors);
    return result;
}
