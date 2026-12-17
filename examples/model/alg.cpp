#include "defs.h"

namespace math {
using T = sample;

T add(T a, T b) { return a + b; }
int add(int a, int b) { return a + b; }

void bump(int& v, bool& b) {
    ++v;
    b = !b;
}

struct X { int a; };

int get(const X *p) { return p->a; }
X *get_handle() {
    static X value{42};
    return &value;
}
}  // namespace math
