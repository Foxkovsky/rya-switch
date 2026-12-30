#ifndef RYA_AUTO_H
#define RYA_AUTO_H
#include <windows.h>
BOOL rya_standard_layout(HKL layout);
HKL rya_opposite(HKL layout);
BOOL rya_start(void);
void rya_stop(void);
void rya_tick(void);
#endif
