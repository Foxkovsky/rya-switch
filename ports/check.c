// C ABI smoke tests. Independent expected values and guards on both sides.
#include "rya.h"
#include <stdio.h>
#include <string.h>

static int failures;

static void check(const uint16_t *input, size_t count, const uint16_t *expected,
                  size_t size, uint32_t flags, int line) {
    uint16_t data[128] = {0xA55A};
    if (count > 126 || size != count * sizeof(*data)) {
        fprintf(stderr, "Invalid test vector at line %d\n", line);
        ++failures;
        return;
    }
    memcpy(data + 1, input, size);
    data[count + 1] = 0x5AA5;
    rya_switch_utf16(data + 1, count, flags);
    if (data[0] != 0xA55A || data[count + 1] != 0x5AA5 || memcmp(data + 1, expected, size)) {
        fprintf(stderr, "Conversion or buffer guard failed at line %d\n", line);
        ++failures;
    }
}

#define CHECK(input, expected, flags) \
    check(u##input, sizeof(u##input) / 2 - 1, u##expected, sizeof(u##expected) - 2, flags, __LINE__)

int main(void) {
    rya_switch_utf16(NULL, 0, 0);
    CHECK("", "", RYA_REVERSE);
    CHECK("Ghbdtn? vbh!\r\n🙂", "Привет, мир!\r\n🙂", 0);
    CHECK("руддщ\0цщкдв", "hello\0world", RYA_REVERSE);
    CHECK("кгые", "rust", RYA_REVERSE);
    CHECK("щзутсщву вуузыуул", "opencode deepseek", RYA_REVERSE);
    CHECK("ghbdtn мир 中", "привет мир 中", 0);
    CHECK("`~@#|?", "ёЁ\"№/,", 0);
    CHECK("Hello, world!", "Hello? world!", RYA_REVERSE);
    CHECK("@£", "Э№", RYA_GB);
    CHECK("Э№", "@£", RYA_REVERSE | RYA_GB);
    CHECK("\\|", "ёЁ", RYA_MAC);
    CHECK("ёЁ", "\\|", RYA_REVERSE | RYA_MAC);
    CHECK("#~", "ёЁ", RYA_MAC | RYA_GB);
    CHECK("ёЁ", "#~", RYA_REVERSE | RYA_MAC | RYA_GB);
    if (failures) return 1;
    puts("Rya Switch: UTF-16 checks passed");
    return 0;
}
