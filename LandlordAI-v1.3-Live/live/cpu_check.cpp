// cpu_check.exe: prints "avx2" when this CPU and Windows can run the AVX2 builds
// (fast_policy.exe, advisor_score.exe), otherwise "sse2".
//
// Built for plain x86-64 (SSE2, no AVX: python -B build.py cpu_check), so it runs on any 64-bit CPU.
// live/fast_policy.py runs it once; on "sse2" it uses fast_policy_sse2.exe and
// advisor_score_sse2.exe, the same decision11.cpp built the same way (same decisions).
#include <cpuid.h>
#include <cstdio>

static unsigned long long xcr0() {
    unsigned lo, hi;
    __asm__ volatile("xgetbv" : "=a"(lo), "=d"(hi) : "c"(0));
    return (static_cast<unsigned long long>(hi) << 32) | lo;
}

int main() {
    unsigned a, b, c, d;
    bool avx2 = false;
    // CPUID.1:ECX bit 27 = OSXSAVE (Windows uses XSAVE, so xgetbv may run), bit 28 = AVX
    if (__get_cpuid(1, &a, &b, &c, &d) && (c & (1u << 27)) && (c & (1u << 28))
        && (xcr0() & 6) == 6                                   // Windows saves the XMM and YMM registers
        && __get_cpuid_count(7, 0, &a, &b, &c, &d) && (b & (1u << 5)))   // CPUID.7.0:EBX bit 5 = AVX2
        avx2 = true;
    std::puts(avx2 ? "avx2" : "sse2");
    return 0;
}
