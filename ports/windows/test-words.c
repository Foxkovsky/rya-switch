// Fixed samples only. This test needs neither an interactive desktop nor an IME.
#define WIN32_LEAN_AND_MEAN
#include <windows.h>
#include <objbase.h>
#include <stdio.h>
#include <wchar.h>
#include "spell.h"
#include "rya.h"

static const struct Sample {
    LPCWSTR input, expected;
    int ru;
} cases[] = {
    {L"ghbdtn\u00a0", L"привет\u00a0", 0}, {L"руддщ\u00a0", L"hello\u00a0", 1},
    {L"b\u00a0rfr ", L"и\u00a0как ", 0}, {L"f nen\u00a0", L"а тут\u00a0", 0},
    {L"f\u00a0test ", L"f\u00a0test ", 0}, {L"ghbdtn\u200b", L"ghbdtn\u200b", 0},
    {L"ghbdtn ", L"привет ", 0}, {L"Ghbdtn ", L"Привет ", 0},
    {L"руддщ ", L"hello ", 1}, {L"кгые ", L"rust ", 1},
    {L"щзутсщву ", L"opencode ", 1}, {L"вуузыуул ", L"deepseek ", 1},
    {L"d nhtt ", L"в трее ", 0}, {L"NHTT ", L"NHTT ", 0},
    {L"f nen ", L"а тут ", 0}, {L"lj;lm ", L"дождь ", 0},
    {L"[kt, ", L"хлеб ", 0}, {L"nhfrnjh ", L"трактор ", 0},
    {L"test ", L"test ", 0}, {L"her ", L"her ", 0}, {L"рук ", L"рук ", 1},
    {L"https://ghbdtn.com ", L"https://ghbdtn.com ", 0},
    {L"Ввод ghbdtn! ", L"Ввод привет! ", 0}, {L"проверка ", L"проверка ", 1},
    {L"f test ", L"f test ", 0}, {L"ghbdtn@example.org ", L"ghbdtn@example.org ", 0},
    {L"ghbdtn_1 ", L"ghbdtn_1 ", 0}, {L"теsт ", L"теsт ", 0},
    {L"ghbdtn.rs ", L"ghbdtn.rs ", 0}, {L"ghbdtn", L"ghbdtn", 0}
};

static int verify(struct Sample sample, RyaKnown known) {
    wchar_t text[128];
    size_t count = wcslen(sample.input);
    if (count >= ARRAYSIZE(text)) return 1;
    wcscpy(text, sample.input);
    size_t n = rya_auto_utf16(text, count, sample.ru, known);
    return wcscmp(text, sample.expected) || n > count ||
           (n > 0) != (wcscmp(sample.input, sample.expected) != 0);
}

int wmain(void) {
    if (FAILED(CoInitializeEx(NULL, COINIT_APARTMENTTHREADED))) return 2;
    spell_start();
    int errors = 0;
    for (size_t i = 0; i < ARRAYSIZE(cases); ++i) {
        if (verify(cases[i], NULL) || verify(cases[i], spell_known)) {
            printf("Failed sample %u\n", (unsigned)i);
            ++errors;
        }
    }
    printf("%u samples with and without spell checker\n", (unsigned)ARRAYSIZE(cases));
    if (spell_known(L"hello", 0) == 1 && spell_known(L"привет", 1) == 1) {
        // Not in the portable fallback vocabulary.
        errors += verify((struct Sample){L"rfhfylfi ", L"карандаш ", 0}, spell_known);
        errors += verify((struct Sample){L"rfhfylfi ", L"rfhfylfi ", 0}, NULL);
        puts("System dictionaries: en-US and ru-RU");
    } else {
        puts("SKIP extra vocabulary: both language packs required");
    }
    spell_stop();
    CoUninitialize();
    printf("Failed checks: %d\n", errors);
    return errors ? 1 : 0;
}
