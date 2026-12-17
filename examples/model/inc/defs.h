#pragma once
#include <stdint.h>

#define WORD uint16_t
typedef WORD base;
typedef base sample;

#ifdef __cplusplus
extern "C" {
#endif
sample sum(const sample a[3], sample *other);
void scale(int data[], int len);
#ifdef __cplusplus
}
#endif
