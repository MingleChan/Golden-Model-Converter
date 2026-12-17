#include "defs.h"
#include <stdbool.h>

static int twice(int a) { return a * 2; }

sample sum(const sample *a, sample *other) {
    return a[0] + a[1] + a[2] + (other ? *other : 0);
}

void scale(int data[], int len) {
    for (int i = 0; i < len; i++) data[i] = twice(data[i]);
}

bool positive(int i) { return i > 0; }
