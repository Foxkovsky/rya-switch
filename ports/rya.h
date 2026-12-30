#ifndef RYA_H
#define RYA_H
#include <stddef.h>
#include <stdint.h>

enum { RYA_REVERSE = 1, RYA_MAC = 2, RYA_GB = 4 };

/* In-place physical key conversion. Give exclusive access to count initialized
   UTF-16 code units, excluding any terminator. Nothing is retained. */
void rya_switch_utf16(uint16_t *text, size_t count, uint32_t flags);
/* Windows auto-correction on explicitly supplied text. 0 means leave it alone. */
typedef int (*RyaKnown)(const uint16_t *word, int ru);
size_t rya_auto_utf16(uint16_t *text, size_t count, int from_ru, RyaKnown known);
#endif
