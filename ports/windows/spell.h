#ifndef RYA_SPELL_H
#define RYA_SPELL_H
#include <stdint.h>
int spell_start(void);
void spell_stop(void);
int spell_known(const uint16_t *word, int ru);
#endif
